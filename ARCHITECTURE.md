# Architecture

This document describes the target architecture and the parts that exist today. What is implemented, and with
what evidence, is tracked in [docs/implementation-status.md](docs/implementation-status.md). The reasons behind each
choice are in [docs/architecture/design-decisions.md](docs/architecture/design-decisions.md), and the threat model is
in [docs/security/security-model.md](docs/security/security-model.md).

## Goals and non-goals

Goals:

- Broad, honest OpenStack coverage through official APIs.
- A small, predictable MCP tool surface.
- Security decisions in one place, read-only by default.
- Explicit cloud, region and project scope for every call.
- Layers that can be tested without an MCP client or a cloud.

Non-goals:

- One MCP tool per REST endpoint.
- Arbitrary URL, HTTP or shell access.
- Silently switching scope.
- Hiding OpenStack authorization: Keystone and oslo.policy stay the authority.

## Layers

```mermaid
flowchart TB
    subgraph Clients
        C1[Claude Code / Desktop / VS Code / other MCP clients]
    end
    subgraph Protocol["A. MCP protocol layer (openstack_mcp.mcp)"]
        T[stdio / Streamable HTTP + bearer auth]
        S[Low-level mcp Server: tools/list, tools/call, resources, prompts]
    end
    subgraph Core["Tool registry + execution engine (openstack_mcp.tools, openstack_mcp.core)"]
        R[ToolSpec registry: Pydantic input/output models, risk, permissions]
        E[Executor: validate → scope → policy → confirm → run in worker thread → normalize → audit → size cap]
    end
    subgraph Security["E. Security & policy (openstack_mcp.security)"]
        P[PolicyEngine: mode, max risk, allowlists]
        CF[Confirmation: preview + single-use token / elicitation]
        A[Audit events]
    end
    subgraph Adapters["C. Service adapters (openstack_mcp.services)"]
        RD[Resource descriptors: list/get with field allowlists]
        OD[Operation descriptors: SDK method or declared REST call, risk, microversion]
    end
    subgraph Conn["B. Connection + F. discovery (openstack_mcp.core)"]
        CM[ConnectionManager: one Connection per (cloud, region, project)]
        D[Discovery: catalog, versions, microversions, Neutron extensions]
    end
    SDK[openstacksdk / keystoneauth]
    OS[(OpenStack APIs)]

    C1 --> T --> S --> R --> E
    E --> P & CF & A
    E --> RD & OD
    RD & OD --> CM
    D --> CM
    CM --> SDK --> OS
```

### A. MCP protocol layer: `openstack_mcp.mcp`

- Built on the **low-level** `mcp.server.lowlevel.Server` from the official `mcp` 2.x SDK. It implements `on_list_tools` and `on_call_tool` over our own registry, so input and output JSON Schemas come straight from Pydantic models (strict, `additionalProperties: false`). No private SDK attributes are used.
- The SDK negotiates protocol versions in two eras. Older clients use the handshake (`2024-11-05` … `2025-11-25`). Current clients use the stateless `2026-07-28` revision with `server/discover`.
- Transports:
  - **stdio** (default). Stdout is reserved for protocol frames, and all logging goes to stderr.
  - **Streamable HTTP**. It binds to loopback by default, uses the SDK's DNS-rebinding protection (allowed hosts and origins), and requires a bearer token when bound to any non-loopback address.
  - SSE is deprecated in the spec and not offered.
- This layer contains no OpenStack logic. Everything below it can be tested without MCP.

### Tool registry: `openstack_mcp.tools`

Every tool is a `ToolSpec` with these fields:
- name, title and description;
- an input model (Pydantic, `extra="forbid"`) and an output model;
- **risk** (READ, LOW, MEDIUM or HIGH);
- typical required role and service type;
- toolset (`core`, `compute`, `network`, …);
- a handler that receives a resolved `ExecutionContext`.

Tools are registered **only if policy allows their risk level**, so a read-only server does not list write tools at
all. Operators can also limit which toolsets are listed.

### B. Connection layer: `openstack_mcp.core.connection`

- Credentials always come from openstacksdk's own loader (`clouds.yaml`, `OS_CLOUD`, `OS_*` variables). This covers password, application-credential, token and every other keystoneauth plugin. TLS options are `cacert` and `verify`.
- `ConnectionManager` keeps one `Connection` per `(cloud, region, project)` scope. It creates each connection lazily under a lock and closes all of them on shutdown.
- After authenticating, it checks that the token's project equals the requested project. This catches application credentials, which cannot be rescoped.
- TLS verification cannot be turned off unless the cloud profile explicitly allows insecure transport.

### C. Service adapters: `openstack_mcp.services`

Each service (identity, compute, network, …) is one package that declares two things:
- **Resource descriptors** for the generic read path:
  - resource name and SDK list/get callables;
  - allowed filters;
  - whether the service paginates;
  - whether the resource is project-owned (for the ownership check);
  - the output field allowlist.
- **Operation descriptors** for actions:
  - name, input model and risk;
  - the SDK call, or a **declared REST operation** (method, path template with typed parameters, microversion);
  - preview function, ownership check and final-state poller.

Adapters do not call MCP and do not make policy decisions. They receive an already-authorized context.

High-level tools (`list_servers`, `create_server`, …) are thin `ToolSpec`s over the same descriptors. A typed tool and
the generic `execute_service_operation` therefore run exactly the same code and the same checks.

### D. Execution engine: `openstack_mcp.core.execution`

A single `Executor.run()` handles every tool call, in this order:

1. Validate input (Pydantic).
2. Resolve the `ExecutionScope` from the arguments and the profile defaults. The scope is never switched silently, and it is echoed in every result.
3. `PolicyEngine.authorize(tool, risk, scope)`.
4. For HIGH-risk tools, run the **confirmation workflow**: preview, then a token or elicitation (see the security model).
5. Run the handler in a bounded worker-thread pool (`anyio.to_thread.run_sync` with a `CapacityLimiter`), with a deadline.
6. Normalize exceptions into `ToolError` categories.
7. Emit an audit event for every write.
8. Serialize and enforce the response-size cap. Oversized results fail; they are never truncated silently.

There are **no automatic retries for non-idempotent calls**. Reads may be retried by keystoneauth on connection
errors only, as configured per cloud.

### E. Security: `openstack_mcp.security`

The policy engine, confirmation tokens, audit events and log redaction live here. See the security model.

### F. Discovery: `openstack_mcp.core.discovery`

Discovery reads the token's service catalog and each endpoint's version document (`min_version`/`max_version`). For
Neutron it also reads the extension list. Each service is then classified as one of:

| State | Meaning |
|---|---|
| `not_in_catalog` | Service unavailable in this cloud or region |
| `unauthorized` | Endpoint exists but discovery was denied (401/403) |
| `unreachable` | Endpoint exists but did not answer (timeout, TLS, DNS) |
| `available` | Endpoint answered; combined with this server's support level: `supported`, `partial`, `adapter_only` (raw REST via declared operations), `not_implemented` |

Results are cached per scope with a TTL.

## Tool surface strategy

The surface is designed so that clients see tens of tools, not thousands.

| Group | Tools | Why |
|---|---|---|
| Context (READ) | `get_execution_scope`, `list_clouds`, `get_openstack_catalog`, `get_service_capabilities`, `get_api_versions` | The model learns where it is and what exists before acting |
| Generic reads (READ) | `list_resource_types`, `list_resources`, `get_resource`, `get_resource_relationships` | One typed path covers every resource in the registry, about 150 across services, without one tool per resource |
| Generic operations | `list_operations`, `execute_service_operation` | Every non-read action is a named, risk-classified, schema-validated operation from a declared catalogue. `list_operations` returns the input schema of each operation |
| High-level (common work) | `list_servers`, `get_server`, `create_server`, `delete_server`, `server_action`, `resize_server`, `list_networks`, `create_network`, `list_volumes`, `attach_volume`, `list_images`, `list_flavors`, `get_project`, `get_resource_quotas`, `get_project_usage`, `get_network_topology`, `get_server_diagnostics` | Ergonomic, fully typed tools for the most frequent tasks |

The table is the target. Implemented so far: all context and generic tools except `get_resource_relationships`,
the dedicated tools for Keystone, Nova, Neutron, Glance, Cinder and Placement, and read tools for Octavia, Designate,
Heat, Swift, Barbican, Manila, Ironic, Magnum, Trove,
Masakari and Mistral (their writes go through `execute_service_operation`), all listed in
[docs/services](docs/services/README.md). `get_resource_quotas` covers compute, network and block storage. Usage is
compute-only (`get_compute_usage`); `get_project_usage` and `get_network_topology` are not implemented yet. Dedicated tools and generic tools share one resource or
operation descriptor, so they behave identically.

Operators choose toolsets (`OPENSTACK_MCP_TOOLSETS`). With default settings in read-only mode, the server lists about
20 tools.

## Multi-cloud, region and project scope

- Configuration names one or more **cloud profiles**. Each profile has:
  - a reference to a `clouds.yaml` cloud entry, or to the environment;
  - allowed regions and a default region;
  - a default project and allowed projects;
  - TLS options;
  - a policy (mode and maximum risk).
- Every tool accepts optional `cloud`, `region` and `project` arguments. Their allowed values appear in the JSON Schema as enums. Omitted values take the profile defaults, and the **resolved scope is returned in every result**.
- Connections are never shared across scopes. A resource ID is always resolved inside the requested scope. Operations on project-owned resources check that the resource's `project_id` matches the scope, even when the credential holds an admin role.

## Long-running operations

Write operations return one of two results:
- `accepted`: the API accepted the request, with the resource ID and its current status;
- the final state, when the caller passed `wait=true`. Polling then runs up to a bounded timeout and reports progress notifications where the client supports them.

Results never present "accepted" as "completed".

## Package layout

```text
src/openstack_mcp/
├── __main__.py            CLI entry: settings → logging → registry → transport
├── config/                Settings (env + YAML), cloud profiles
├── core/                  errors, scope, connection, discovery, execution, pagination, serialization
├── security/              policy, confirmation, audit, redaction
├── services/              base descriptors + one package per OpenStack service
├── tools/                 ToolSpec registry, context/generic/high-level tool definitions
└── mcp/                   low-level MCP server, resources, prompts, transports
```

## Use of the OpenStack code generator

The OpenAPI 3.1 specs from [openstack/codegenerator](https://opendev.org/openstack/codegenerator) are used **at build
time only**, pinned to a revision. They serve three purposes:
- Validate the request parameters of declared REST operations against the spec.
- Seed operation names from its `metadata/*.yaml`, for example the 41 named Nova server actions.
- Report coverage: which spec operations have a declared operation here.

They are never turned into one tool per operation at runtime. See ADR-007.
