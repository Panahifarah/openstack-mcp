# Adding a service

A service adapter declares **resources** (things to read) and **operations** (things to change). The generic tools
expose both automatically, and dedicated tools are thin views of them. Compute
(`src/openstack_mcp/services/compute.py`) and Identity (`src/openstack_mcp/services/identity.py`) are the reference
adapters.

## 1. Check what exists

- The service's entry in `src/openstack_mcp/services/catalog.py` gives its official service type, and says whether
  openstacksdk has a proxy (`SdkSupport.PROXY`), only a bare adapter (`ADAPTER`) or nothing (`NONE`).
- Look at the openstacksdk resource classes. The attribute names you will read are the keys of
  `Resource().to_dict(computed=False)`, not the wire names:

  ```sh
  uv run python -c "from openstack.network.v2 import network as m; print(sorted(m.Network().to_dict(computed=False)))"
  uv run python -c "from openstack.network.v2 import network as m; print(sorted(m.Network._query_mapping._mapping))"
  ```

## 2. Declare resources

```python
class Network(SdkModel):  # the output model is an allowlist: list only safe fields
    id: str
    name: str | None = None
    status: str | None = None
    project_id: str | None = None


class NetworkFilters(Args):  # Args forbids unknown keys; filters become SDK query params
    name: str | None = Field(default=None, max_length=255)


REGISTRY.resource(
    ResourceDescriptor(
        "network",
        "network",
        "Networks visible to the project.",
        Network,
        list_fn=lambda ctx, q, parent: ctx.conn.network.networks(**q),
        get_fn=lambda ctx, ident, parent: ctx.conn.network.get_network(ident),
        filters=NetworkFilters,
        marker_supported=True,
        owner_attr="project_id",
    )
)
```

Rules:

- **Allowlist outputs.** Never add passwords, secrets, private keys, tokens, `user_data` or connection info to
  an output model. `tests/unit/test_tool_catalog.py` rejects the obvious names.
- **Filter names must be query parameters the SDK accepts.** Do not offer `all_projects` or other cross-project
  switches.
- `owner_attr` names the attribute that holds the owning project. Reading by ID then refuses resources of other
  projects (`scope_denied`).
- `marker_supported=True` only when the API really pages with markers. The framework then sends
  `limit = page size + 1`.
- A resource that only exists under a parent, such as a server's interfaces, sets `parent="server_id"`.
  `list_fn` receives the parent ID and must check that the parent is owned (see `_owned_server`).

## 3. Declare operations

```python
class NetworkRef(Args):
    network_id: Uuid


def _target(ctx, p):  # looks the resource up: proves it exists and is owned
    net = ctx.conn.network.get_network(p.network_id)
    ensure_owned(ctx, net, "project_id", "network")
    return Target(type="network", id=net.id, name=net.name)


def _delete(ctx, p) -> ActionResult:
    ctx.conn.network.delete_network(p.network_id, ignore_missing=False)
    return ActionResult(
        operation="network.network.delete",
        resource_type="network.network",
        resource_id=p.network_id,
        final=True,
    )


REGISTRY.operation(
    OperationDescriptor(
        "network",
        "network",
        "delete",
        "Delete network",
        "Deletes a network.",
        Risk.HIGH,
        NetworkRef,
        _delete,
        target=_target,
        dependencies=_ports_on_network,
        consequences=("Deletes the network and its subnets.",),
    )
)
```

Rules:

- **Risk** follows [ADR-008](../architecture/design-decisions.md):
  - READ never changes anything.
  - LOW is reversible and local.
  - MEDIUM creates resources, costs money or changes configuration.
  - HIGH deletes, interrupts, moves, or changes access or exposure.

  When unsure, choose the higher level.
- HIGH operations need a `target`. The registry refuses them otherwise. Add `dependencies` for anything a human
  should see before approving, such as attached volumes, ports or child projects.
- `execute` calls `target` first, so the ownership check also runs on execution, not only in the preview.
- Asynchronous work returns `final=False` and calls `ctx.accepted()`. Offer `wait` only with a bounded poll (`poll`,
  `wait_seconds`) and report `final=True` only when the final state was observed.
- Never accept or return secrets. If an API returns one (for example, application credential creation), do not
  implement that operation.
- Operations of adapter-only services (`SdkSupport.ADAPTER` in `services/catalog.py`) use declared REST calls
  (`services/rest.py`: `RestCall`, `request`, `items`, `one`) and set `declared_rest=True`. Declare paths relative
  to the major version's root and confirm every path, wrapper key and field in the service's api-ref; test filters
  on the wire, because openstacksdk's query validation does not cover them.

## 4. Dedicated tools (optional)

Add them only for frequent tasks. Use the factories in `src/openstack_mcp/tools/factory.py`:

- `list_tool`, `get_tool`: typed reads of a resource;
- `operation_tool`: one operation as a tool, with the policy-dependent `dry_run` and `confirmation_token` added;
- `dispatch_tool`: one tool over several operations, where each call's risk is the chosen operation's risk.

Register them in `all_tool_specs()` in `src/openstack_mcp/app.py`. Add the toolset name to `KNOWN_TOOLSETS`
(`config/settings.py`) and `SERVICE_TOOLSETS` (`tools/factory.py`).

## 5. Tests and documentation

- Unit tests against `fake_cloud` with the service's responses mocked
  (see `tests/unit/test_compute_tools.py`). At minimum:
  - output allowlisting;
  - a foreign-project `scope_denied`;
  - each HIGH operation's preview, then execution with the token;
  - the request body sent.
- `tests/unit/test_tool_catalog.py` must still pass at every policy level.
- Add `docs/services/<service>.md` with its tables generated from the registry. Update
  `docs/implementation-status.md`, `docs/services/README.md` and `CHANGELOG.md`.
- Mark everything **Unit Tested** until it has run against a real cloud.
