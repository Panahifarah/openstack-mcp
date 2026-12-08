# Competitive analysis: existing OpenStack MCP servers

Research date: 2026-12-08. Every project was inspected at the source level at the revision named below.
No code from these repositories was executed, installed or imported, and none of their test suites were run.
Findings are labelled **[code]** (seen in source), **[docs]** (claimed only in README or other docs) or
**[inferred]**. Line-level evidence was collected during research and is summarised here. Re-check against
the named revision before relying on a single detail.

## 1. Projects and revisions

| # | Project | Revision inspected | Licence | Status |
|---|---|---|---|---|
| 1 | [mertkislakci/mcp-openstack](https://github.com/mertkislakci/mcp-openstack) | `d06c11a` (2026-04-30) | MIT | **GitHub fork of #2, frozen.** Its tree hash `2680e6d…` is identical to call518 commit `d06c11a`; 0 commits ahead, about 245 behind. Analysed as an April 2026 snapshot of #2, not as an independent design. |
| 2 | [call518/MCP-OpenStack-Ops](https://github.com/call518/MCP-OpenStack-Ops) | `7e44e94` (2026-12-08), tag 5.1.7 | MIT (the copyright line names an unrelated 2015 author, likely a template leftover) | Active, single main maintainer, 420 commits |
| 3 | [oomchiller/openstack-mcp-server](https://github.com/oomchiller/openstack-mcp-server) | `160a6fc` (2026-11-04), v0.1.2 | Apache-2.0 | Hardened rewrite of #4, keeps #4's history and credits it in NOTICE |
| 4 | [openstack-kr/python-openstackmcp-server](https://github.com/openstack-kr/python-openstackmcp-server) | `eba3e6f` (2026-04-04, default branch `develop`), PyPI 1.0.0 | Apache-2.0 | Low activity (previous commit 2025-10-29) |
| 5 | [Akrog/mcp-openstack](https://github.com/Akrog/mcp-openstack) | `3f9c369` (2025-06-06) | **None** (no licence file, so all rights reserved) | Single-commit proof of concept, empty submodules |

Also investigated:

- [openstack/openstacksdk](https://opendev.org/openstack/openstacksdk) 4.26.0 (2026-11-26).
- [modelcontextprotocol/python-sdk](https://github.com/modelcontextprotocol/python-sdk) `mcp` 2.3.0 (2026-10-02).
- The OpenStack code generator. The link given in the brief (`github.com/openstack/openstack-code-generator`) does not exist. The project is [opendev.org/openstack/codegenerator](https://opendev.org/openstack/codegenerator) (HEAD `4f593dc`, 2026-12-08, Apache-2.0), and its GitHub mirror is empty.

> **Licence consequence.** No code is copied from any project. Ideas from #2 and #1 (MIT) and #3 and #4
> (Apache-2.0) may be re-implemented independently. Nothing may be taken from #5, which has no licence.

## 2. Feature comparison matrix

| Capability | #2 call518 (current) | #1 mertkislakci (= #2 at 2026-04) | #3 oomchiller | #4 openstack-kr | #5 Akrog |
|---|---|---|---|---|---|
| Language / size (src) | Python, ~27.2k LOC | Python, ~20.5k LOC | Python, ~2.2k LOC | Python, ~2.9k LOC | YAML config + bridge fork |
| MCP library | standalone `fastmcp` 4.2.6 (on `mcp` 2.3.0) | standalone `fastmcp` 3.2.0 | official `mcp` 1.30 (`mcp.server.fastmcp`) | standalone `fastmcp` 2.11 | fork of `conorbranagan/mcp-openapi` |
| Tools (registered) | 72 read by default; 128 with writes; 130 with Rally | 41 read + 51 write = 92 | 32 read + 31 write = 63 | 75 (no read/write split) | 46 (one per REST GET operation) |
| Tool style | one tool per resource family; `set_*` tools with free-string `action` | same | one tool per operation, `Literal` enums | one tool per operation; `action_server` | one tool per REST operation |
| Structured output (`outputSchema`) | No: JSON or markdown strings | No: strings | **Yes**: Pydantic models | **Yes**: Pydantic models | No: raw text |
| Tool annotations | `readOnlyHint` on reads only | None | **Full** (title, read-only, destructive, idempotent, open-world) | None | Wrong: every tool marked destructive (case bug) |
| Resources / prompts | 0 / 0 | 0 / 3 | 1 / 1 (opt-in) | 0 / 1 | 0 / 0 |
| Transports | stdio, streamable HTTP (stateless) | stdio, streamable HTTP | stdio, streamable HTTP (loopback default) | stdio, streamable HTTP | SSE only, on 0.0.0.0 |
| OpenStack access | openstacksdk; raw REST for Aodh and parts of Heat/Nova/Octavia; gnocchiclient | openstacksdk; `requests` with hard-coded `http://` for some health checks | openstacksdk only | openstacksdk only | direct REST to fixed URLs |
| Event loop | **Blocks**: 121 of 130 async tools call the sync SDK directly | Blocks: all tools | **Worker thread** (`anyio.to_thread`) | Blocks: sync tools run on the loop | async HTTP |
| Services with tools | Nova, Neutron, Cinder, Glance, Keystone, Heat, Octavia, Barbican, Gnocchi, Aodh | Nova, Neutron, Cinder, Glance, Keystone, Heat, Octavia | Nova, Neutron, Glance, Cinder, Keystone (catalog reads only) | Nova, Neutron, Glance, Cinder, Keystone | Nova, Cinder, Glance, Placement (GET only) |
| Placement / Swift / Designate / Ironic / Manila | None | None | None | None | Placement reads only |
| Tests | 588 `def test_` (1518 collected cases claimed); live destructive check script | 1 test, needs a live cloud | 91 test functions, FakeCloud + in-memory MCP client, mypy strict, 90% coverage gate | 142 mock tests | None |
| Live validation record | Yes: 2026-11-30 on 2026.2, 128/128 tools called, 125 passed | No | No: writes marked experimental | No | No |
| CI | pytest (ruff configured but not run) | PyPI publish only | ruff, format, mypy, pytest + container smoke test | ruff + pytest, py3.10–3.13 | None |
| Packaging | PyPI, Docker, MCPO proxy, Claude Desktop `.mcpb` | Docker (root, source mounted) | GHCR multi-arch image, MCP Registry; no PyPI | PyPI | None |

## 3. Architecture comparison

**#2 call518 (and #1).** Layout: `mcp_main.py`, then `tools/` (130 one-file tool modules), then `functions.py` (re-exports), then `services/`, then openstacksdk.
- Settings are read from the environment at import time and spread across modules.
- Connections are cached in a module-level global.
- Optional multi-user HTTP mode builds a connection per request from application-credential headers.
- The thin tool layer and the per-service modules separate the code well. But tool logic, formatting and policy decisions are mixed inside the service functions. Outputs are strings, so no schema contract exists between layers.

**#3 oomchiller.** The best-engineered of the five, but narrow:
- Settings are a frozen dataclass, validated once.
- `Cloud` holds a per-project connection cache under a lock.
- A `Registrar` wraps each sync tool function. It runs the function in a worker thread, maps errors to categories, checks response size, and logs the call.
- Output models are Pydantic allowlists.
- Unknown arguments are rejected by patching **private FastMCP internals** (`_tool_manager`, `fn_metadata.arg_model`), which ties it to `mcp<2`.
- Write tools are registered only when two settings are both enabled.

**#4 openstack-kr.** One class per service registers its methods explicitly.
- `openstack.connect()` runs on **every tool call**, so every call means a new Keystone authentication and no caching.
- The cloud name is process-global and can be changed by a tool. That affects every client.

**#5 Akrog.** OpenAPI 3.1 specs generated with the code generator (Nova 2.100, Cinder 3.71, Glance 2.16, Placement 1.39; 654 operations) are filtered to GET operations and regex-selected paths.
- The fork of `mcp-openapi` then builds one FastMCP server per service and creates each tool with `exec()`.
- Tokens are fetched client-side and forwarded to fixed service URLs. There is no catalog lookup and TLS verification is off.

## 4. MCP capabilities comparison

- **Structured output and schemas.** Only #3 and #4 produce `outputSchema`/`structuredContent`. #2 returns strings everywhere, so clients cannot validate results and models must parse text.
- **Annotations.** Only #3 sets every hint correctly. #2 marks only reads. #5's annotations are wrong.
- **Strict inputs.**
  - #3 rejects unknown arguments (through private internals) and encodes bounds and enums in the schema.
  - #2 rejects unsupported parameters explicitly in code.
  - #2's `action` is a free string, not an enum.
  - #5 types every parameter `Any`.
- **Server instructions.** #2 keeps a short instructions file under 4 KiB, enforced by a test. #3 has a short instructions string. Both are good practice.
- **Elicitation / confirmation.** None of the projects uses elicitation or any confirmation step.
- **Protocol version.** All projects predate or ignore the 2026-07-28 revision (stateless protocol, `server/discover`, multi-round-trip input requests). Only #2 runs on an `mcp` 2.x stack.

## 5. OpenStack service coverage

| Service | #2 call518 | #3 oomchiller | #4 openstack-kr | #5 Akrog |
|---|---|---|---|---|
| Keystone | projects, users, roles, role assignments, domains, groups, services; writes for project/user/role(create)/domain/group | regions, domains, projects, services, endpoints (read) | regions, domains, projects | none |
| Nova | broad: lifecycle and 20+ actions, migrations, events, server groups, keypairs, flavors, hypervisors, usage; bulk actions by filter | lifecycle subset (no reboot/resize/migrate/rebuild), hypervisors, aggregates, services | servers (13 simple actions), flavors (read) | GET operations |
| Neutron | networks, subnets, ports, routers, SGs + rules, FIPs, port forwarding, agents, QoS | networks, subnets, ports, routers, SGs (no rules), FIPs, agents | networks, subnets, ports, FIPs, routers, SGs (no rules) | none |
| Glance | metadata CRUD, members, visibility; **no upload/import/download** | list/get, web-download import, delete | import, from volume | GET operations |
| Cinder | volumes, snapshots, backups, types, QoS, groups, transfers | volumes, attachments, services | volumes, attachments | GET operations |
| Heat | stacks CRUD + validate | none | none | none |
| Octavia | 14 read + 11 write tools | none | none | none |
| Barbican | secrets, containers, orders, ACLs (payloads excluded by design) | none | none | none |
| Telemetry | Gnocchi (non-OpenStack since 2017), Aodh (raw REST) | none | none | none |
| Placement, Swift, Designate, Ironic, Manila, Magnum, Trove, others | none | none | none | Placement GET |

**Conclusion:** no existing project covers Placement (except GET-only #5), Swift, Designate, Ironic, Manila or any of the
other optional services. Coverage beyond the six core services is the largest gap.

## 6. Authentication comparison

| | #2 | #3 | #4 | #5 |
|---|---|---|---|---|
| clouds.yaml / `OS_CLOUD` | **No** | Yes (openstacksdk loader) | Yes | Client-side only |
| `OS_AUTH_URL` | **No**: `OS_AUTH_HOST` + port, endpoints built by hand | Yes | Yes | No |
| Application credentials | Multi-user HTTP mode only (per-request headers) | Yes | Yes (via clouds.yaml) | No |
| Token auth | No | Implicitly via keystoneauth plugins | Implicitly | Forwarded token |
| TLS default | **HTTPS without CA disables verification** with a warning | Refuses `verify: false` and `http://` unless explicitly allowed | SDK default | **Off** |
| Custom CA | `OS_CACERT` | PEM in env, written to a 0600 temp file | clouds.yaml | No |
| Multi-cloud | No | No | Global, switchable by a tool (unsafe) | No |
| Multi-region | No | No | No | No |
| Project scoping | Current project; cross-project reads behind a flag + policy | **Allowlist as schema enum**, checked before auth; post-auth project check | None | None |
| Connection caching | Module-global cache | Per-project cache under a lock | **None**: re-authenticates every call | None |

## 7. Security comparison

| Control | #2 | #3 | #4 | #5 |
|---|---|---|---|---|
| Read-only default | Yes: write tools not registered unless `ALLOW_MODIFY_OPERATIONS=true` | Yes: two gates, write tools not registered | **No** | GET filter at build time |
| Risk classification | Read/write only | Read/write + per-tool destructive hint | None | None (all "destructive") |
| Confirmation for destructive ops | **None** | **None** | **None** | n/a |
| Dry-run | None | None | None | n/a |
| Bulk destructive operations | **Yes**: a substring filter can act on up to 100 servers in one call | No | Unbounded bulk floating-IP creation | n/a |
| Ownership check on by-ID operations | Partial | **None**: admin identity can reach other projects by ID | None; can take another project's free FIP with admin creds | None |
| Audit log | Multi-user mode only | Per-call line at INFO, but default level is WARNING; no resource IDs | None | None |
| Secret handling | Good log redaction in multi-user mode; Barbican payloads excluded. **`set_users` reads a password from *any* server env var the model names** (`password_env`), e.g. `OS_PASSWORD` | Output allowlists; SDK loggers capped at CRITICAL; fixed error strings | `get_cloud_config` masks only keys named `password`; app-credential secrets and tokens returned; SDK debug logging on by default | Token in debug logs |
| Secrets returned to model | #1 snapshot: keypair private keys, rescue admin password; token prefix logged at INFO | No | Yes (see above) | n/a |
| HTTP transport auth | One static shared bearer token, off by default; multi-user mode refuses non-HTTPS | **None** (loopback only by default) | **None** | **None**, binds 0.0.0.0 |
| Arbitrary REST / shell | No shell; raw REST limited to fixed paths | None | None | Regex-selected REST paths (over-broad) |
| SSRF vectors | — | `create_image` makes Glance fetch any http(s) URL | Same pattern | — |
| Error leakage | Raw SDK messages returned as success-shaped text | Fixed category messages (too opaque, see §9) | `None` returned for actions/deletes | Raw response text |

## 8. Testing and deployment comparison

- **#2** has the strongest live evidence:
  - `scripts/live_tool_check.py` creates resources, waits for their final states and cleans up.
  - `docs/validation.md` records dated runs against a 2026.2 single-node cloud.
  - Its unit suite is large. CI does not lint.
- **#3** has the best development process:
  - A numbered SPEC with a requirement-to-test traceability table.
  - `FakeCloud`, which records every SDK call.
  - In-memory MCP client tests, mypy strict and a coverage gate.
  - A container smoke test with `--read-only` and a non-root user.
  - uv `exclude-newer` as a supply-chain delay.
  - It has no live tests at all.
- **#4** has mock-based tests only. Its connection manager is untested.
- **#5** and **#1** have effectively no tests.

## 9. Strengths and weaknesses

**#2 call518.**
- Strengths:
  - Widest practical coverage and the only live-validated project.
  - Clean paging contract (`limit`, `marker`, `has_next`, server cap).
  - Write tools hidden in read-only mode.
  - `set_*` tools refuse read actions and point to the right `get_*` tool.
  - Cross-project reads need an operator flag and Keystone policy, and results warn when they may have been narrowed.
  - Hardened multi-user mode.
  - Destructive live-test harness with cleanup.
- Weaknesses:
  - Event-loop blocking.
  - String outputs.
  - Mega-tools with a free-string `action`.
  - No clouds.yaml or `OS_AUTH_URL`.
  - TLS silently disabled without a CA.
  - Bulk destructive writes without confirmation.
  - `password_env` secret-selection flaw.
  - Errors returned as normal text.
  - Global mutable state.

**#3 oomchiller.**
- Strengths: registration-time write gating, worker-thread execution, `limit+1` bounded listing with a `complete`/`next_marker` envelope, a hard response-size cap that fails instead of truncating, project allowlist encoded in the schema, Pydantic output allowlists, TLS-insecure refusal, and its engineering process.
- Weaknesses:
  - Narrow coverage.
  - Error mapping loses information: quota 403s are reported as "missing role, do not retry", 429 and 413 as internal bugs, and `BadRequest` detail is dropped, so agents cannot correct themselves.
  - No confirmation, audit trail, ownership checks, polling, HTTP auth or multi-region.
  - Depends on private SDK internals.

**#4 openstack-kr.**
- Strengths: compact Pydantic response models with aliases, Cinder `connection_info` allowlist, explicit per-service registration lists.
- Weaknesses:
  - No write gating.
  - Re-authenticates on every call.
  - Process-global cloud switching.
  - Masks secrets by key name, so many secrets leak.
  - SDK debug logging on by default.
  - New images default to public.
  - Type bugs, for example flavor IDs typed `int`.

**#5 Akrog.** Strength: it demonstrates that the code generator's OpenAPI specs can drive a tool surface. Weaknesses:
- No licence, tests, catalog use or TLS.
- `exec()`-generated tools with `Any` parameters.
- Microversions ignored.
- Every tool marked destructive.
- Unbounded raw output.

## 10. Ideas worth adopting (re-implemented independently)

1. Register write tools only when policy allows them, and make contradictory settings a startup error (#3, #2).
2. Run the synchronous SDK in a bounded worker-thread pool, consuming generators inside the thread (#3).
3. Bounded listing (`limit+1`, `islice`), a uniform list envelope with `complete`/`next_marker`, limits in the schema, and a hard response-size cap that fails instead of truncating (#3, #2).
4. A project allowlist checked before authentication, the post-auth `current_project_id` check, and per-scope cached connections under a lock (#3).
5. Output models as **field allowlists**, which act as redaction. Cap SDK loggers. Config errors never echo values (#3, #4).
6. Explicit `project_id` filtering on Neutron lists, because Neutron returns all projects' resources to admins (#3).
7. Short, test-enforced server instructions limited to cross-tool rules (#2).
8. Write tools reject read actions and name the right read tool (#2).
9. Warn when cross-project results may have been narrowed by policy (#2).
10. A destructive live-check harness that waits for final states and always cleans up, and validation records that separate live checks from unit tests (#2).
11. A spec-to-test traceability table, a recording fake cloud, in-memory MCP client tests and a container smoke test (#3).
12. Code-generator `metadata/*.yaml` as the starting list of resource and action names. Nova `/action` is split into 41 named actions (#5, code generator).

## 11. Ideas worth avoiding

1. Calling the synchronous SDK from `async def` handlers (#1, #2, #4).
2. Free-string `action` mega-tools that mix reads and writes (#1, #2).
3. String-only outputs (#1, #2, #5).
4. Building endpoints from host and port instead of the Keystone catalog (#1, #2, #5).
5. Disabling TLS verification when no CA is given (#1, #2, #5).
6. Re-authenticating per call, or process-global switchable cloud state (#4).
7. Masking secrets by key name instead of allowlisting output fields (#4).
8. Bulk destructive operations selected by substring, without preview or confirmation (#2).
9. Letting the model choose which server-side secret source is read (#2 `password_env`).
10. Lossy error categories that hide quota errors, rate limits or validation detail (#3).
11. Reporting success for simulated or stub functionality (#1: simulated alarms, placeholder logs).
12. One tool per REST operation, risk derived from the HTTP method, `exec()`-based generation, `Any`-typed parameters (#5).
13. Unauthenticated HTTP transport bound to non-loopback addresses (#4, #5; #1 example config).
14. Depending on private attributes of the MCP SDK (#3).

## 12. Opportunities for a better implementation

- **Coverage.** No project covers Placement properly, or Swift, Designate, Ironic, Manila and the optional services. openstacksdk 4.26 has real proxies for most of them.
- **Correct protocol.** Use the official `mcp` 2.x low-level server with our own registry. That gives strict JSON Schemas from Pydantic, full annotations, structured output, the 2026-07-28 stateless protocol with dual-era compatibility, and no private internals.
- **Explicit execution scope.** Every call resolves to an explicit `(cloud, region, project)` scope, and every result reports it. Multi-cloud and multi-region come from configuration, never from model-controlled switching.
- **Risk-tiered policy.** Risk levels READ/LOW/MEDIUM/HIGH, a configurable maximum risk, and a confirmation workflow for HIGH operations with a dry-run preview. Use elicitation where the client supports it, and a single-use confirmation token otherwise. Plus ownership checks on by-ID operations and audit events for every write.
- **Breadth without tool explosion.** A small set of high-level tools for common work. Typed generic read tools over a curated resource registry. One `execute_service_operation` tool over a declared, risk-classified operation catalogue that includes a controlled REST extension mechanism. No arbitrary URLs.
- **Honest errors.** Normalized categories that still pass through a sanitized OpenStack fault message, and detect quota, rate-limit and conflict errors.
- **Version awareness.** Discover API versions and microversions from each endpoint's version document. Negotiate per operation, and report when the SDK's typed resources lag the cloud. For example, the SDK knows Nova up to 2.100, while 2026.2 Nova supports up to 2.104.
- **Evidence-based status.** Every service's status is backed by unit tests and, separately, by live checks against DevStack.
