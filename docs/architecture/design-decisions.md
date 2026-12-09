# Design decisions

Short ADRs. Each records the context, the decision, the alternatives considered and the trade-off accepted. Supersede
an ADR by adding a new one. Do not rewrite an accepted ADR.

## ADR-001: Independent implementation, Apache-2.0

- **Context:** five existing projects were analysed (see [competitive analysis](../research/competitive-analysis.md)). Their licences are MIT, Apache-2.0, or none at all.
- **Decision:**
  - Write a new code base under Apache-2.0, the licence openstacksdk and the OpenStack ecosystem use. It includes a patent grant.
  - Copy no code. Ideas are re-implemented.
- **Trade-off:** more initial work than forking #2 or #3. In exchange, we avoid #2's blocking architecture and string outputs, #3's narrow scope and dependence on private APIs, and any licence ambiguity.

## ADR-002: Python 3.12+, uv, ruff, mypy, pytest

- **Decision:**
  - `requires-python = ">=3.12"`. CI tests 3.12, 3.13 and 3.14. openstacksdk 4.26 supports 3.11–3.14 and `mcp` 2.3 supports ≥3.10.
  - uv with a committed `uv.lock` and `exclude-newer`, for reproducible, supply-chain-delayed resolution.
  - ruff for linting and formatting, mypy (strict) for type checking, pytest for tests.
- **Trade-off:** 3.11 users are excluded. In exchange we can use modern typing (`type` statements, PEP 695) without backports.

## ADR-003: Official `mcp` SDK, low-level server, own tool registry

- **Context:**
  - In `mcp` 2.x the bundled FastMCP was renamed `MCPServer`, and `mcp.server.fastmcp` raises an import error.
  - The standalone `fastmcp` package (4.x, Apache-2.0) adds a second abstraction layer.
  - #3 needed private internals to get strict input schemas.
- **Decision:**
  - Use `mcp>=2.3,<3` and its low-level `Server`, with `on_list_tools` and `on_call_tool` handlers driven by our `ToolSpec` registry.
  - Pydantic models produce the input and output schemas.
- **Alternatives:**
  - `MCPServer` decorators: they derive schemas from function signatures, which makes strictness and dynamic scope enums awkward.
  - Standalone `fastmcp`: an extra dependency, and it ties our domain code to its abstractions.
- **Trade-off:** we write about 200 lines of glue that FastMCP would otherwise provide. In exchange, the domain layer is fully independent of the MCP framework, which the brief requires.

## ADR-004: openstacksdk as the integration layer, plus declared REST operations

- **Decision:**
  - All calls go through openstacksdk proxies.
  - Where the SDK has no typed resource (Aodh, Watcher, CloudKitty, Zun, Tacker, Blazar, Freezer, Adjutant), or needs a microversion newer than the SDK's (Nova > 2.100, Cinder > 3.65, Manila > 2.82), we use **declared REST operations**. Each one names:
    - the service type;
    - the HTTP method;
    - a path template with typed, URL-encoded parameters;
    - a request-body model;
    - the microversion;
    - the risk level.
  - Declared operations execute on the service's keystoneauth `Adapter` (`conn.<service>.request(...)`). That adapter resolves the endpoint from the catalog for the scope's region and interface, and injects auth and microversion headers.
- **Never:**
  - accept URLs or paths from the model;
  - run CLI subprocesses or shell.
- **Trade-off:** declared operations must be maintained by hand. This is mitigated by validating them against the code generator's specs (ADR-007).

## ADR-005: Synchronous SDK in a bounded worker pool

- **Context:** the SDK has no async API, and #1, #2 and #4 block the event loop.
- **Decision:**
  - Handlers are synchronous functions run via `anyio.to_thread.run_sync`, using a `CapacityLimiter` (default 8) and a per-call deadline.
  - SDK generators are consumed inside the worker thread.
  - Each scope has its own `Connection`, created under a lock.
  - Thread-safety of a single shared `Connection` is not documented upstream, so the number of concurrent calls per connection is limited (default 4) by a per-scope semaphore.
- **Trade-off:** a thread per in-flight call. That is acceptable for tens of concurrent calls, and it is simpler and safer than re-implementing the SDK asynchronously.

## ADR-006: Small tool surface with a typed generic path

- **Context:**
  - One tool per operation means about 2,000 tools, and about 100k tokens for just four services in #5's approach.
  - Free-string action tools (#2) are hard for models to use correctly.
- **Decision:**
  - About 20 context and generic tools, plus about 17 high-level tools.
  - Generic tools take `service` and `resource` (or `operation`) as **enums** generated from the registry, so models cannot invent names.
  - Operators can limit toolsets.
- **Trade-off:** for the generic path, the operation's parameter schema is returned by `list_operations` rather than embedded in the tool schema. `execute_service_operation` validates `params` server-side against that schema and returns field-level errors. This costs one extra round-trip.

## ADR-007: OpenAPI specs at build time only

- **Context:** the code generator publishes OpenAPI 3.1 for 14 services (about 1,992 operations). The specs are uneven:
  - descriptions are missing for 44% of Neutron operations;
  - microversions are expressed only as `x-openstack` extensions;
  - Nova's `/action` endpoint mixes read and destructive operations.
- **Decision:**
  - Pin a spec revision under `scripts/`. A check script validates declared REST operations and produces a coverage report.
  - Risk is always assigned by a human, never derived from the HTTP method.
- **Trade-off:** we don't get coverage automatically. In exchange, every exposed operation is reviewed.
- **Implementation (2026-12-09):** the codegenerator publishes its specs only as Zuul build artifacts. The pinned
  build has specs for 15 services (2,030 operations); the repository keeps a derived operation index rather than the
  17 MB of YAML. See [OpenAPI specs](../development/testing.md#openapi-specs).

## ADR-008: Read-only default, risk tiers, registration-time gating

- **Decision:**
  - Four risk levels:
    - READ: no state change.
    - LOW: reversible and low impact, for example metadata and tags.
    - MEDIUM: creates or modifies infrastructure.
    - HIGH: destructive or disruptive, for example deletes, security-group rule changes, role removal, migrations and power-off.
  - Policy has a mode (`read_only` by default, or `read_write`) and a `max_risk`.
  - Tools above the allowed risk are **not registered**. The executor re-checks at call time, as defence in depth.
  - HIGH requires confirmation (ADR-009).
- **Trade-off:** changing policy needs a restart. That is deliberate, because a running server's capability set never changes underneath a client.

## ADR-009: Confirmation workflow

- **Context:**
  - A model can call a tool twice, so a server-side token alone proves only that the *model* saw a preview, not that a human approved.
  - MCP elicitation reaches the human, but client support varies. Claude Code supports it. For local Claude Desktop servers the evidence conflicts.
- **Decision:** HIGH operations always run in two phases.
  1. The call without confirmation returns a **preview**: target, scope, consequences, dependency findings, and a single-use HMAC token bound to tool, arguments, scope and expiry (default 300 s). Nothing changes.
  2. The second call must carry that token.
  - If the client declares elicitation, the server also asks the user through elicitation (form mode, a boolean plus the resource name) before executing. A decline aborts.
  - The `destructiveHint` annotation lets clients apply their own approval prompt.
  - The documentation states plainly that, **without elicitation, human approval depends on the client's tool-approval settings**.
- **Trade-off:** one extra round-trip for HIGH operations.
- **Implementation (2026-12-09):** elicitation asks for a boolean only, not the resource name: the executor asks
  before the handler runs and does not know the resolved name. The question shows the arguments (IDs) and scope
  instead. Profiles can refuse HIGH calls from clients without elicitation (`require_elicitation`). See the
  [security model](../security/security-model.md#human-approval-through-elicitation).

## ADR-010: Errors are categories plus sanitized detail

- **Decision:**
  - A closed set of categories: `invalid_argument`, `not_found`, `forbidden`, `unauthenticated`, `quota_exceeded`, `conflict`, `rate_limited`, `unavailable`, `timeout`, `unsupported`, `policy_denied`, `confirmation_required`, `response_too_large`, `internal`.
  - Each error includes a `retryable` flag and the OpenStack fault message, sanitized: URLs, tokens and IP-like credentials removed, length capped. The request ID is included when available.
  - Quota detection uses status and body (403/413 with "quota", Neutron 409 `OverQuota`).
  - Tool errors are returned as MCP `isError` results so the model can correct itself. Protocol errors stay JSON-RPC errors.
- **Trade-off:** fault messages can contain deployment detail. The sanitizer and length cap limit this, and the documentation names it as residual risk.
- **Implementation (2026-12-09):** the categories in code are `invalid_argument`, `not_found`, `forbidden`,
  `unauthenticated`, `quota_exceeded`, `conflict`, `rate_limited`, `unavailable`, `timeout`, `unsupported`,
  `not_configured`, `policy_denied`, `scope_denied`, `confirmation_invalid`, `confirmation_declined`,
  `response_too_large` and `internal` (`src/openstack_mcp/core/errors.py`). A missing token yields a preview, not an
  error, so `confirmation_required` is not used.

## ADR-011: Configuration

- **Decision:**
  - Server settings come from `OPENSTACK_MCP_*` environment variables and an optional YAML file (`OPENSTACK_MCP_CONFIG`). Both are validated once at startup into frozen Pydantic models.
  - Cloud credentials stay in `clouds.yaml` or `OS_*` variables, read by openstacksdk. Our configuration only *references* cloud entries and never holds secrets.
  - Validation errors name the setting, never its value.
- **Trade-off:** two configuration sources. This is deliberate, so that our files never hold secrets.

## ADR-012: Protocol version support

- **Decision:**
  - Support everything `mcp` 2.3 negotiates: handshake era `2024-11-05` to `2025-11-25`, and stateless `2026-07-28`.
  - Document `2026-07-28` as the primary target.
  - Do not use deprecated features: SSE transport, sampling, roots, logging.
- **Trade-off:** some features (elicitation via `InputRequiredResult`) behave differently per era. The SDK abstracts this, and tests cover both eras.
