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
