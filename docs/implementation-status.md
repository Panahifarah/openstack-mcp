# Implementation status

Last updated: 2026-12-08. Working tree before the first commit. Python 3.13.5, `mcp` 2.3.0, openstacksdk 4.26.0.

Statuses: Planned · Researching · In Progress · Implemented · Unit Tested · Integration Tested · Documented · Verified.
**Unit Tested** means tested against mocks or a fake catalog only. **Integration Tested** needs a real OpenStack, such as
DevStack. **Verified** needs a dated live record. Nothing below has been integration tested or verified yet.

## Test evidence

| Group | Result | Command |
|---|---|---|
| Unit, security and MCP tests (fake catalog via requests-mock, in-process and subprocess MCP clients) | **87/87 (100%)**, 0 skipped | `uv run pytest` |
| Line + branch coverage | 83% | `uv run pytest --cov` |
| Lint / format / types | ruff clean, ruff format clean, mypy `--strict` clean (25 source files) | `uv run ruff check`, `uv run ruff format --check`, `uv run mypy src` |
| Live OpenStack (DevStack or other) | **Not run** | — |

## Foundation (Phase 2)

| Component | Status | Evidence / notes |
|---|---|---|
| Settings (env + YAML), cloud profiles, validation without echoing values | Unit Tested, Documented | `tests/unit/test_settings.py`, [configuration](configuration.md) |
| Scope resolution and allowlists (cloud, region, project) | Unit Tested | `tests/unit/test_scope_and_pagination.py` |
| Connection manager: clouds.yaml / `OS_*`, per-scope cache, post-auth project check | Unit Tested | Fake Keystone in `tests/unit/test_context_tools.py`; real loader in `tests/security/test_transport_security.py` |
| TLS policy: refuse `http://` auth URL and `verify: false` unless `allow_insecure` | Unit Tested | `tests/security/test_transport_security.py` |
| Error normalization and sanitizing | Unit Tested | `tests/unit/test_errors.py`. Quota detection uses message heuristics; live fault bodies not yet compared |
| Bounded pagination (`limit+1`), page envelope | Unit Tested | Used by no OpenStack tool yet |
| Policy engine, registration-time gating, executor re-check | Unit Tested | `tests/unit/test_executor.py` |
| Confirmation tokens (HMAC, single use, bound to tool, args, scope; TTL) | Unit Tested | `tests/security/test_confirmation.py` |
| Dry-run previews | Unit Tested | Synthetic tools only |
| Audit events for writes | Unit Tested | `tests/unit/test_executor.py::test_audit_events` |
| Logging to stderr, SDK loggers capped, redaction filter | Unit Tested | `tests/security/test_logging.py` |
| Worker-thread execution with limiter, per-scope semaphore, call deadline | Unit Tested | Timeout path tested. The concurrency limit is not stress-tested |
| Response size cap (fails, never truncates) | Unit Tested | `test_response_size_cap` |
| MCP low-level server, strict schemas, annotations, structured output | Unit Tested | `tests/mcp/test_protocol.py`, both protocol eras (`2025-11-25` handshake, `2026-07-28` stateless) |
| stdio transport | Unit Tested | `tests/mcp/test_transports.py` (subprocess) |
| Streamable HTTP + static bearer + Host check | Unit Tested | `tests/mcp/test_transports.py` (subprocess, loopback) |
| Elicitation-based confirmation | Planned | ADR-009, Phase 6 |
| OAuth 2.1 resource-server mode for HTTP | Planned | Phase 6 |
| Resources and prompts | Planned | Phase 3–6 |
| Long-running operation polling (`wait=true`, progress) | Planned | Phase 3 |
| Rate limiting | Planned | Phase 6 |

## Tools

| Tool | Risk | Status |
|---|---|---|
| `list_clouds` | read | Unit Tested |
| `get_execution_scope` | read | Unit Tested (fake Keystone) |
| `get_openstack_catalog` | read | Unit Tested (fake catalog) |
| `get_service_capabilities` | read | Unit Tested (fake catalog). `probe=true` path only tested indirectly |
| `get_api_versions` | read | Unit Tested (fake Nova version document). Neutron extension listing not tested |
| Generic read tools, operation catalogue, high-level tools | Planned | Phase 3 |

## OpenStack services

No service adapter is implemented yet. `get_service_capabilities` reports `not_implemented` for every service, and
it computes that from the registry, not from a table.

| Service | Status |
|---|---|
| Keystone, Nova, Neutron, Glance, Cinder, Placement | Planned (Phase 3) |
| Swift, Octavia, Designate, Heat, Barbican, Manila, Ironic, Magnum, Trove, Masakari, Cyborg, Mistral, Zaqar | Planned (Phase 4, SDK proxies) |
| Aodh, Watcher, CloudKitty, Zun, Tacker, Blazar, Freezer, Adjutant | Planned (Phase 4, declared REST operations) |
| Senlin, Monasca and other retired projects | Not planned (retired upstream; see the [capability matrix](research/openstack-capability-matrix.md)) |
