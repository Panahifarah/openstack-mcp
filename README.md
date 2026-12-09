# openstack-mcp

A Model Context Protocol (MCP) server for OpenStack, designed to be secure, aware of cloud, region and project
scope, and honest about what it supports. It is built on the official MCP Python SDK and openstacksdk.

> **Status: pre-alpha (Phase 3 of 8).** The foundation is in place, along with adapters for Keystone, Nova, Neutron,
> Glance, Cinder and Placement, generic tools and dedicated tools. Everything is tested against mocked API responses only.
> **Nothing has been verified against a live cloud.** See [implementation status](docs/implementation-status.md)
> for evidence per feature.

## Why another OpenStack MCP server

The five existing projects were analysed at the source level; see the
[competitive analysis](docs/research/competitive-analysis.md). None of them combines:
- broad service coverage;
- typed structured output;
- calls that never block the event loop;
- explicit multi-cloud, region and project scope;
- read-only defaults with risk tiers;
- a confirmation workflow for destructive operations;
- audit events.

This project is designed to do all of these.

## Architecture

```mermaid
flowchart LR
    Client[MCP client] -->|stdio / Streamable HTTP| MCP[MCP layer: low-level mcp Server]
    MCP --> Exec[Executor: validate → scope → policy → confirm → worker thread → normalize → audit → size cap]
    Exec --> Adapters[Service adapters]
    Adapters --> Conn[Connection manager: one Connection per cloud, region, project]
    Conn --> SDK[openstacksdk / keystoneauth] --> OS[(OpenStack APIs)]
```

Details: [ARCHITECTURE.md](ARCHITECTURE.md), [design decisions](docs/architecture/design-decisions.md),
[security model](docs/security/security-model.md), [roadmap](docs/architecture/roadmap.md).

## Feature matrix

| Feature | State |
|---|---|
| stdio and Streamable HTTP transports; MCP protocol `2024-11-05` … `2025-11-25` (handshake) and `2026-07-28` (stateless) | Unit tested |
| `clouds.yaml`, `OS_*` variables, any keystoneauth plugin (password, application credential, token) | Unit tested (loader); live unverified |
| Multiple clouds, region and project allowlists, explicit scope in every result | Unit tested |
| Read-only default, risk tiers, write tools hidden unless allowed | Unit tested |
| Preview + single-use confirmation token for high-risk operations; dry-run | Unit tested (synthetic tools) |
| Human approval of confirmed high-risk calls through MCP elicitation (both protocol eras), optional per profile | Unit tested (in-process MCP clients); no real client checked |
| Audit events, log redaction, TLS enforced by default | Unit tested |
| Context tools: `list_clouds`, `get_execution_scope`, `get_openstack_catalog`, `get_service_capabilities`, `get_api_versions` | Unit tested (fake catalog) |
| Generic tools: `list_resource_types`, `list_resources`, `get_resource`, `list_operations`, `execute_service_operation` | Unit Tested (mocked APIs) |
| [Keystone](docs/services/identity.md) and [Nova](docs/services/compute.md): 23 resource types, 50 operations, dedicated tools such as `list_servers`, `delete_server`, `server_action`, `grant_project_role` | Unit Tested (mocked APIs); live unverified |
| [Neutron](docs/services/network.md), [Glance](docs/services/image.md), [Cinder](docs/services/block_storage.md), [Placement](docs/services/placement.md) (read-only): 19 resource types, 37 operations, dedicated tools such as `list_networks`, `create_security_group_rule`, `list_volumes`, `delete_volume`, plus `get_resource_quotas` | Unit Tested (mocked APIs); live unverified |
| [Octavia](docs/services/load_balancer.md), [Designate](docs/services/dns.md), [Heat](docs/services/orchestration.md), [Swift](docs/services/object_store.md): 12 resource types, 23 operations (through `execute_service_operation`), read tools such as `list_load_balancers`, `list_dns_recordsets`, `list_stacks`, `list_objects` | Unit Tested (mocked APIs); live unverified |
| [Barbican](docs/services/key_manager.md) (metadata only), [Manila](docs/services/shared_file_system.md), [Ironic](docs/services/baremetal.md), [Magnum](docs/services/container_infra.md): 12 resource types, 15 operations (through `execute_service_operation`), read tools such as `list_secrets`, `list_shares`, `list_baremetal_nodes`, `list_coe_clusters` | Unit Tested (mocked APIs); live unverified |
| [Trove](docs/services/database.md), [Masakari](docs/services/instance_ha.md), [Cyborg](docs/services/accelerator.md), [Mistral](docs/services/workflow.md), [Zaqar](docs/services/message.md): 16 resource types, 3 operations; mostly read-only, read tools `list_database_instances`, `list_workflow_executions`, `list_ha_notifications` | Unit Tested (mocked APIs); live unverified |
| [Aodh](docs/services/alarm.md), [Watcher](docs/services/resource_optimization.md), [CloudKitty](docs/services/rating.md), [Zun](docs/services/application_container.md), [Blazar](docs/services/reservation.md) through declared REST calls: 14 resource types, 6 operations; generic tools only | Unit Tested (mocked APIs); live unverified |
| Tacker, Freezer, Adjutant | Deferred (see [services](docs/services/README.md#deferred-services)) |
| MCP resources and prompts, OAuth for HTTP | Planned |

The supported OpenStack services, their API versions and SDK support are listed in the
[capability matrix](docs/research/openstack-capability-matrix.md).

## Installation

The package is not yet published. To run from source:

```sh
git clone <this repository> openstack-mcp && cd openstack-mcp
uv sync
OS_CLOUD=mycloud uv run openstack-mcp --check-config
```

Requires Python 3.12 or newer. Development uses 3.13.

**Container image** (not yet published; build it locally). It runs as uid 10001 with no package installer, and works
with a read-only root filesystem:

```sh
docker build -t openstack-mcp .
docker run --rm -i --read-only --cap-drop ALL --security-opt no-new-privileges \
  --user "$(id -u):$(id -g)" -v ~/.config/openstack/clouds.yaml:/etc/openstack/clouds.yaml:ro \
  -e OS_CLOUD=mycloud openstack-mcp
```

`--user` matters when `clouds.yaml` is private (mode 600): the container user must be able to read it. The server
warns at startup when it cannot. For HTTP, see [configuration](docs/configuration.md); a non-loopback bind needs a
bearer token file.

## Configuration and authentication

Credentials stay in `clouds.yaml` or the `OS_*` variables, and are never stored in this server's configuration:

```yaml
# ~/.config/openstack/clouds.yaml  (application credential, recommended)
clouds:
  mycloud:
    auth_type: v3applicationcredential
    auth:
      auth_url: https://keystone.example.com/v3
      application_credential_id: "<id>"
      application_credential_secret: "<secret>"
    region_name: RegionOne
    cacert: /etc/ssl/certs/my-ca.pem   # custom CA
```

Read-only is the default. To allow writes, set **both** `OPENSTACK_MCP_READ_ONLY=false` and
`OPENSTACK_MCP_MAX_RISK=low|medium|high`. All settings and the multi-cloud YAML format are in
[docs/configuration.md](docs/configuration.md).

## Client integration

Claude Code 2.1.340 has been checked live, headless and read-only only (2026-12-09, see
[live checks](docs/implementation-status.md#live-checks)); Claude Desktop and VS Code have not.

**Claude Code** (stdio):

```sh
claude mcp add openstack --env OS_CLOUD=mycloud -- uv --directory /path/to/openstack-mcp run openstack-mcp
```

**Claude Desktop** (`claude_desktop_config.json`):

```json
{
  "mcpServers": {
    "openstack": {
      "command": "uv",
      "args": ["--directory", "/path/to/openstack-mcp", "run", "openstack-mcp"],
      "env": { "OS_CLOUD": "mycloud" }
    }
  }
}
```

**Claude Desktop bundle** (`.mcpb`, not yet published): `scripts/release/build_mcpb.sh` packs `mcpb/manifest.json`
with the tracked package source into `dist/openstack-mcp-<version>.mcpb` (needs uv and Node.js). Installing it asks
for your `clouds.yaml`, the cloud name, read-only (on by default) and the maximum risk; no password is entered
into Claude Desktop. The host installs the locked dependencies with uv.

**Streamable HTTP:**

```sh
OS_CLOUD=mycloud OPENSTACK_MCP_TRANSPORT=streamable-http uv run openstack-mcp   # http://127.0.0.1:8000/mcp
```

To bind to a non-loopback address you must set `OPENSTACK_MCP_HTTP_BEARER_TOKEN_FILE`. Put TLS in front of the
server, for example with a reverse proxy.

Docker images are planned for Phase 8.

## Security model

- OpenStack RBAC is the real boundary. Use least-privilege credentials.
- Defence in depth on top of it:
  - read-only by default;
  - tools above the allowed risk are not even listed;
  - each call's scope is checked against allowlists;
  - high-risk operations require a preview and a single-use token;
  - writes are audited;
  - secrets are never logged or returned.
- A confirmation token proves only that the server previewed the call. It does not prove that a human approved it.
  When the client supports elicitation, the server also asks the human before executing. See
  [docs/security/security-model.md](docs/security/security-model.md) and [SECURITY.md](SECURITY.md).

## Development and testing

```sh
uv run pytest && uv run ruff check && uv run mypy src
```

See [docs/development/testing.md](docs/development/testing.md) and [CONTRIBUTING.md](CONTRIBUTING.md).

## License

Apache-2.0. See [LICENSE](LICENSE).
