# Configuration

Configuration is validated once at startup. Invalid settings stop the server with exit code 2. The error names the
setting and never prints its value.

**Credentials never go in this server's configuration.** Each cloud profile refers either to a `clouds.yaml` entry
(`os_cloud`) or to the standard `OS_*` environment variables, and openstacksdk reads those itself. Every keystoneauth
plugin works: password, `v3applicationcredential`, `v3token` and others.

## Single cloud from environment variables

| Variable | Meaning | Default |
|---|---|---|
| `OS_CLOUD` | `clouds.yaml` entry to use. Without it, `OS_AUTH_URL` and the other `OS_*` variables are used | unset |
| `OS_CLIENT_CONFIG_FILE`, `OS_CLIENT_SECURE_FILE` | Location of `clouds.yaml` / `secure.yaml` | openstacksdk search path |
| `OPENSTACK_MCP_CLOUD_NAME` | Profile name shown to clients | `default` |
| `OPENSTACK_MCP_REGIONS` | Comma-separated allowed regions; the first is the default | cloud default |
| `OPENSTACK_MCP_PROJECT_IDS` | Comma-separated allowed project IDs; the first is the default | credential's project only |
| `OPENSTACK_MCP_READ_ONLY` | `false` to allow writes (also set `OPENSTACK_MCP_MAX_RISK`) | `true` |
| `OPENSTACK_MCP_MAX_RISK` | `read`, `low`, `medium` or `high` | `read` |
| `OPENSTACK_MCP_ALLOW_URL_IMPORT` | Allow operations that make a service fetch a caller-supplied URL | `false` |
| `OPENSTACK_MCP_REQUIRE_ELICITATION` | Refuse high-risk operations unless the client can ask the human through elicitation | `false` |
| `OPENSTACK_MCP_ALLOW_INSECURE` | Allow `http://` auth URLs or `verify: false`. Test clouds only | `false` |
| `OPENSTACK_MCP_API_TIMEOUT` | Seconds per OpenStack API request | `60` |

## Server settings

| Variable | Meaning | Default |
|---|---|---|
| `OPENSTACK_MCP_CONFIG` | Path to a YAML file (see below). Environment variables override its server settings | unset |
| `OPENSTACK_MCP_TRANSPORT` | `stdio` or `streamable-http` | `stdio` |
| `OPENSTACK_MCP_TOOLSETS` | Comma-separated toolsets to list: `context`, `generic`, `identity`, `compute`, `network`, `image`, `block_storage`, `placement`, `load_balancer`, `dns`, `orchestration`, `object_store`, `key_manager`, `shared_file_system`, `baremetal`, `container_infra`, `database`, `instance_ha`, `accelerator`, `workflow`, `message`, `alarm`,
`resource_optimization`, `rating`, `application_container`, `reservation`. `context` tools are always listed. The generic tools only reach the resources and operations of the listed service toolsets | all |
| `OPENSTACK_MCP_LOG_LEVEL` | `DEBUG`, `INFO`, `WARNING`, `ERROR`. Output goes to stderr, and SDK loggers never go below `WARNING` | `WARNING` |
| `OPENSTACK_MCP_AUDIT_FILE` | Write audit events to this file instead of stderr | stderr |
| `OPENSTACK_MCP_AUDIT_READS` | Also audit read calls | `false` |
| `OPENSTACK_MCP_HTTP_HOST`, `_PORT`, `_PATH` | HTTP bind address and endpoint path | `127.0.0.1`, `8000`, `/mcp` |
| `OPENSTACK_MCP_HTTP_BEARER_TOKEN_FILE` | File containing the shared bearer token. **Required** when binding to a non-loopback address | unset |
| `OPENSTACK_MCP_HTTP_STATELESS` | Stateless Streamable HTTP: no session, any instance can serve any request. Clients on protocol 2025-11-25 or earlier then cannot be asked for approval (no back channel): HIGH-risk calls rely on the confirmation token alone, with a warning, or are refused when `require_elicitation` is set. `false` keeps sessions, so those clients are asked; 2026-07-28 clients are asked either way | `true` |
| `OPENSTACK_MCP_HTTP_ALLOWED_HOSTS`, `_ALLOWED_ORIGINS` | Comma-separated `Host` and `Origin` allowlists (DNS-rebinding protection) | bind address and `localhost` |
| `OPENSTACK_MCP_DEFAULT_LIST_LIMIT`, `_MAX_LIST_LIMIT` | List page sizes | `50`, `500` |
| `OPENSTACK_MCP_MAX_RESPONSE_BYTES` | Results above this size fail with `response_too_large` | `524288` |
| `OPENSTACK_MCP_CALL_TIMEOUT_SECONDS` | Deadline per tool call | `120` |
| `OPENSTACK_MCP_WORKER_THREADS`, `_PER_SCOPE_CONCURRENCY` | Worker pool size, and concurrent calls per connection | `8`, `4` |
| `OPENSTACK_MCP_MAX_CALLS_PER_MINUTE` | Tool calls per minute, all tools and clouds together; above it calls fail with `rate_limited`. `0` disables | `600` |
| `OPENSTACK_MCP_MAX_WRITES_PER_MINUTE` | Executed writes (low risk and above; not previews or dry runs) per minute and cloud. `0` disables | `30` |

## Several clouds: YAML file

```yaml
# OPENSTACK_MCP_CONFIG=/etc/openstack-mcp/config.yaml
default_cloud: lab
toolsets: [compute, network]
clouds:
  - name: prod
    os_cloud: prod            # entry in clouds.yaml
    regions: [RegionOne, RegionTwo]
    projects: [0123456789abcdef0123456789abcdef]
    # policy omitted: read-only
  - name: lab
    os_cloud: devstack
    allow_insecure: true      # DevStack without TLS; never in production
    policy:
      read_only: false
      max_risk: high
```

Rules:
- Profile names must be unique.
- `read_only: false` requires `max_risk` above `read`, and `read_only: true` forbids it. A contradiction is a startup error.
- Tools are registered only up to the highest `max_risk` of any profile. Each call is then checked against its own profile.
- Unknown keys are rejected. That includes `password`, which does not belong here.

## Validate without starting

```sh
OS_CLOUD=mycloud openstack-mcp --check-config
```
