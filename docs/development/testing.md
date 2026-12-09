# Testing

```sh
uv sync                     # dev dependencies included
uv run pytest               # all unit, security and MCP tests
uv run pytest --cov         # with line + branch coverage
uv run ruff check && uv run ruff format --check && uv run mypy src
```

## Layers

| Directory | What | Needs a cloud |
|---|---|---|
| `tests/unit/` | Settings, scope, pagination, errors, executor, context tools; Nova and Keystone tools against mocked API responses; tool catalog invariants at every policy level | No |
| `tests/security/` | Confirmation tokens, log redaction, TLS policy of the real `clouds.yaml` loader, CLI output hygiene | No |
| `tests/mcp/` | The server as MCP clients see it: in-process for both protocol eras, plus stdio and Streamable HTTP subprocesses | No |
| `tests/integration/` | Against a real OpenStack (Phase 3). Marked `integration`, and skipped unless `OS_CLOUD` names a **disposable** cloud | Yes |
| `tests/compatibility/` | Per-service compatibility matrix (Phase 7) | Yes |

## OpenAPI specs

`scripts/openapi/` pins one build of the OpenStack codegenerator's OpenAPI specs (ADR-007):

- `pin.json` names the codegenerator change, the Zuul build, the archive URL and its SHA-256.
- `index.json` is derived from that archive and committed: per service and major version, each operation's method,
  path relative to the version root, operation ID, microversion range, deprecation flag and query parameters. The
  specs themselves (about 17 MB of YAML) are not committed.
- `build_index.py` rebuilds the index (network needed; the archive's SHA-256 must match the pin). Zuul keeps build
  artifacts for a limited time: to re-pin, point `pin.json` at a newer successful build of
  `codegenerator-tox-publish-openapi-specs`, update the SHA-256 and rebuild.
- `coverage.py` prints a Markdown report: spec operations per service next to the resource types and operations this
  server registers. Only declared REST calls are matched path by path; SDK-backed operations call openstacksdk methods
  and carry no path, so for them the report compares counts only.

`tests/unit/test_openapi.py` checks, without network access, that every declared REST call of a service with a spec
exists in the spec (method and path, not deprecated, microversion within range) and that REST-backed list filters are
query parameters of the spec's list operation. Services without a published spec (Aodh, CloudKitty, Zun, Blazar) are
listed explicitly; their declarations were checked against the api-ref by hand.

## Fake cloud

`tests/conftest.py::fake_cloud` serves a Keystone v3 token with a full catalog through `requests-mock`, using
keystoneauth's own token fixture. That means the real openstacksdk `Connection`, keystoneauth session, catalog lookup
and error classes all run. Service responses are registered per test with `fake_cloud.mocker.get(...)`.

Mocked tests prove only that our code handles a response *shape*. They do not prove compatibility with a real cloud.
`docs/implementation-status.md` keeps the two kinds of evidence separate.

## Integration tests

`tests/integration/` runs the server's tools against a real cloud through the same executor an MCP client reaches:
previews, confirmation tokens, ownership checks and bounded waits included. The tests create and delete resources,
so they run only when both of these are set:

| Variable | Meaning |
|---|---|
| `OPENSTACK_MCP_IT_CLOUD` | The `clouds.yaml` entry to use. DevStack: `devstack` |
| `OPENSTACK_MCP_IT_DISPOSABLE=yes` | A statement that this cloud may be changed. Never set it for a shared or production cloud |
| `OPENSTACK_MCP_IT_ADMIN_CLOUD` (optional) | An admin entry, for the check that admin listings stay in the call's project. DevStack: `devstack-admin` |
| `OPENSTACK_MCP_IT_ALLOW_INSECURE=true` (optional) | DevStack serves plain HTTP; the server refuses it otherwise |

Without them every integration test is skipped, so `uv run pytest` never touches a cloud.

What they cover:

- every argument-free read tool, and `list_resources` for every top-level resource type. `forbidden`, `not_found`
  and `unsupported` count as correct answers for a member credential; any other error fails;
- network, subnet, router and interface lifecycle, including the remove-interface preview;
- security group rule create and delete through the two-step confirmation;
- volume create, extend and delete with `wait=true`, asserting `final` is true;
- server create, stop, start, console output and delete, when an active CirrOS image exists;
- that a confirmation token works once only;
- with an admin credential, that port, security group and router listings contain only the call's project;
- `test_live_mcp.py`: the server as a subprocess with a real MCP client, over stdio (protocols `2025-11-25` and
  `2026-07-28`) and Streamable HTTP with a bearer token: tool listing, structured results, and a security group
  deletion declined and then approved through elicitation. Over stateless HTTP a `2025-11-25` client is not asked:
  the deletion runs with a warning, or is refused with `require_elicitation`.

Each run names its resources `osmcp-it-<random>-...`. A session-end sweep deletes anything with that prefix through
openstacksdk directly, so a failed test does not leave resources behind, and prints what it removed.

### Running them

- **CI:** `.github/workflows/integration.yml` deploys DevStack with
  [`gophercloud/devstack-action`](https://github.com/gophercloud/devstack-action) (pinned to the v0.20 commit) on
  `ubuntu-24.04`, against `stable/2026.1`, `stable/2026.2` and `master`. It runs weekly, on manual dispatch, and on
  pull requests labelled `integration`. DevStack logs and the JUnit report are uploaded as artifacts.
- **Locally:** run DevStack in a throwaway VM, never on a workstation, since it changes the host substantially. A
  kolla-ansible all-in-one in a VM works too. Its `clouds.yaml` holds only admin entries: create a project and a
  member user for the tests, add them as their own entry, and pass the admin entry as
  `OPENSTACK_MCP_IT_ADMIN_CLOUD`. Tests for services the cloud lacks are skipped. Then
  from a machine that can reach it:

  ```sh
  OPENSTACK_MCP_IT_CLOUD=devstack OPENSTACK_MCP_IT_DISPOSABLE=yes OPENSTACK_MCP_IT_ALLOW_INSECURE=true \
    uv run pytest tests/integration -m integration -rA
  ```

Standard runs never need production credentials.
