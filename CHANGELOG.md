# Changelog

All notable changes are recorded here. Versions follow Semantic Versioning once released.

## [Unreleased]

### Added
- Research: competitive analysis of five OpenStack MCP projects; OpenStack capability matrix (2026.1/2026.2).
- Architecture, ADRs 001–012, security model, roadmap, implementation status.
- Core foundation: settings and cloud profiles, scope resolution, connection manager with post-auth project check,
  TLS policy, error normalization, bounded pagination, policy engine, confirmation tokens, audit events, log
  redaction, executor, tool registry, low-level MCP server over stdio and Streamable HTTP (bearer auth).
- Context tools: `list_clouds`, `get_execution_scope`, `get_openstack_catalog`, `get_service_capabilities`,
  `get_api_versions`.
- Service adapter framework: resource and operation descriptors, output field allowlists, project ownership checks,
  bounded polling for `wait=true`, and per-call risk for tools that dispatch to several operations.
- Identity (Keystone) adapter: 11 resource types and 17 operations. It takes no passwords and creates no
  application credentials.
- Compute (Nova) adapter: 12 resource types and 33 operations, with previews that list dependencies.
- Generic tools: `list_resource_types`, `list_resources`, `get_resource`, `list_operations`,
  `execute_service_operation`.
- Dedicated tools:
  - read: `list_servers`, `get_server`, `list_flavors`, `list_keypairs`, `get_server_console_output`,
    `get_server_diagnostics`, `get_compute_quotas`, `get_compute_usage`, `list_projects`, `get_project`,
    `list_users`, `list_role_assignments`;
  - write: `create_server`, `create_server_snapshot`, `delete_server`, `resize_server`, `rebuild_server`,
    `server_action`, `grant_project_role`, `revoke_project_role`.
- Network (Neutron) adapter: 9 resource types and 20 operations. Listings are pinned to the call's project, and
  changes to exposure (security group rules, floating IPs, router gateways) are high risk.
- Image (Glance) adapter: 1 resource type and 7 operations. Other projects' private images and storage locations
  are never returned. URL import is gated by `allow_url_import`.
- Block Storage (Cinder) adapter: 4 resource types and 10 operations.
- Placement adapter: 5 read-only resource types.
- Dedicated tools for these services, `attach_volume` and `detach_volume`, and cross-service
  `get_resource_quotas`.

- Integration tests against a disposable cloud (`tests/integration/`, opt-in through `OPENSTACK_MCP_IT_CLOUD` and
  `OPENSTACK_MCP_IT_DISPOSABLE=yes`) and a DevStack workflow, weekly and on the `integration` label.

- Load Balancer (Octavia) adapter: 5 resource types and 10 operations. Listings are pinned to the call's project,
  and `wait` polls the load balancer back to `ACTIVE`.
- DNS (Designate) adapter: 2 resource types and 5 operations. Record updates and deletions are high risk and preview
  the current and new records.
- Orchestration (Heat) adapter: 3 resource types and 5 operations. Parameters, templates and outputs are never
  returned; stacks are created from screened inline templates only.
- Object Storage (Swift) adapter: containers and object metadata, 3 operations. Object content is never read and
  nothing changes ACLs.
- Read tools `list_load_balancers`, `get_load_balancer`, `list_dns_zones`, `list_dns_recordsets`, `list_stacks`,
  `get_stack`, `list_stack_events`, `list_containers`, `list_objects`. Writes for these services go through
  `execute_service_operation`.

### Changed
- Tool definitions omit the per-property `title` annotations of the JSON Schemas, to keep tool listings smaller.
- `ExecutionContext.conn` is typed as openstacksdk's `Connection`, so mypy checks every SDK call. Identity and
  Image calls go through `ctx.keystone` and `ctx.glance`, which require API v3 and v2.

### Fixed
- `network.router.add_interface` and `remove_interface` passed `subnet_id=` to openstacksdk, which takes `subnet=`;
  every call failed with a `TypeError`. Found by the new type checking.
- A service missing from the catalog was reported as `not_configured` ("credentials are missing or incomplete")
  because openstacksdk's `ServiceDisabledException` subclasses `ConfigException`. It is now `unsupported`.
