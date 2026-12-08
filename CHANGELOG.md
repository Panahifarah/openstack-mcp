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

### Changed
- Tool definitions omit the per-property `title` annotations of the JSON Schemas, to keep tool listings smaller.
