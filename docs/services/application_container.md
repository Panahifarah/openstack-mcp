# Application container (Zun)

Status: **Unit Tested** against mocked API responses with the real openstacksdk session. **Not yet tested against
a live cloud**, and not enabled in the DevStack job. See [implementation status](../implementation-status.md).

openstacksdk has no typed resources for this service, so the adapter uses **declared REST calls**: fixed paths in
code, typed values encoded into them, and an explicit major API version. See
[declared REST calls](README.md#declared-rest-calls).

- API: Zun v1, microversion `container 1.1`.
- Adapter: `src/openstack_mcp/services/application_container.py`. No dedicated tools; use the generic tools.
- Toolset name: `application_container`.

## Resources

Read with `list_resources` / `get_resource` (`resource` = the key below).

| Resource | Description | Get by ID | Markers | Parent (`parent_id`) | Typical role | Filters |
|---|---|---|---|---|---|---|
| `application-container.capsule` | Capsules (groups of containers) of the project. | yes | no | — | reader | — |
| `application-container.container` | Containers of the project (no environment, command or labels). | yes | no | — | reader | `name`, `status`, `image` |

## Operations

Run with `execute_service_operation` (`operation` = the key below, `params` = the parameters).

| Operation | Risk | Typical role | Parameters | Consequences shown in the preview |
|---|---|---|---|---|
| `application-container.container.delete` | high | member | `container_id` | The container and its local filesystem are deleted. |
| `application-container.container.start` | low | member | `container_id` | — |
| `application-container.container.stop` | medium | member | `container_id` | The container's processes are stopped; its service is unavailable. |

## Behaviour

- **No secrets.** Environment variables, commands, entrypoints, labels and registry references are never returned;
  capsules are returned without their member containers.
- Zun lists only the token's project unless an admin asks for all projects, which this adapter never does.
- Start (low risk) and stop (medium) are accepted asynchronously; delete is high risk, and Zun refuses running
  containers (stop first).

## Known limitations

- Not live tested. No container creation, exec, logs, resize or commit; no capsule changes.
