# Implementation status

Last updated: 2026-12-10. Source: commit `57db893` plus the uncommitted error, redaction and approval tests. Python 3.13.5,
`mcp` 2.3.0, openstacksdk 4.26.0.

Statuses: Planned · Researching · In Progress · Implemented · Unit Tested · Integration Tested · Documented · Verified.
**Unit Tested** means tested against mocks or a fake catalog only. **Integration Tested** needs a real OpenStack, such as
DevStack. **Verified** needs a dated live record. The only live record so far is the partial one in
[live checks](#live-checks); everything not named there is still live unverified.

## Test evidence

| Group | Result | Command |
|---|---|---|
| Unit, security and MCP tests (fake catalog and mocked Keystone, Nova, Neutron, Glance, Cinder, Placement, Octavia, Designate, Heat, Swift, Barbican, Manila, Ironic, Magnum, Trove, Masakari, Mistral, Zaqar, Aodh, Watcher, CloudKitty, Zun and Blazar responses via requests-mock; in-process and subprocess MCP clients) | **809/809 (100%)**, plus 13 integration tests skipped because no cloud was configured. Same result on Python 3.12 and 3.14 | `uv run pytest` |
| Line + branch coverage | 96% (connection manager, policy engine, audit log, discovery, error mapping and log redaction 100%, settings and MCP server 99%; lowest service modules: Heat and Swift 94%: some operations have no own test yet; Barbican, Designate, Magnum, Masakari and Zun 100%, Cinder 96%, Nova 97%, Glance, Keystone, Manila and Octavia 99%, Ironic 98%, Neutron 96%; `__main__` shows 32% because its transports are tested in subprocesses, which coverage does not measure) | `uv run pytest --cov` |
| Lint / format / types | ruff clean, ruff format clean, mypy `--strict` clean (57 source files; SDK calls now type-checked against openstacksdk's own annotations) | `uv run ruff check`, `uv run ruff format --check`, `uv run mypy src` |
| Live OpenStack | **Partial, 2026-12-09:** 12/13 passed, 1 skipped (no Cinder in the cloud) on a kolla-ansible 2026.2 all-in-one, executor and real MCP transports; the CI DevStack matrix has never run. See [live checks](#live-checks) | `.github/workflows/integration.yml`, [testing](development/testing.md#integration-tests) |

## Live checks

**2026-12-09, partial, client application: Claude Code 2.1.340.** Source: commit `aaea1bb`. Same cloud and member
credential. One headless run (`claude -p`, stream-json) with the server loaded for that run only
(`--mcp-config`, `--strict-mcp-config`) over stdio, `OPENSTACK_MCP_READ_ONLY=true`, and only five tools allowed.

- The server connected; Claude Code listed 54 of its tools, the same 54 the server registers read-only, so every
  read-only tool schema was accepted.
- `get_execution_scope`, `list_servers`, `list_networks`, `list_images` and `get_compute_usage` each ran without
  error, and the model's summary matched the cloud (project `osmcp-it`, region `RegionOne`, the CirrOS image, usage
  of the servers earlier test runs created and deleted).
- **Not covered:** write tools and their schemas at higher risk levels (76 tools); the elicitation prompt in
  interactive Claude Code; Claude Desktop; VS Code.

**2026-12-09, partial, second run (MCP transports).** Source: commit `c07b866` plus the working tree of this change,
same cloud and credentials as the first run below. `tests/integration`, all 13 tests: **12/13 passed, 1 skipped**
(volume lifecycle, no Cinder); the 7 tests of the first run passed again.

- **Transports:** the server as a subprocess with the MCP SDK's client: stdio on `2025-11-25` and `2026-07-28`;
  Streamable HTTP with a bearer token, stateful on `2025-11-25` and stateless (the default) on `2026-07-28`. Tool
  listing with output schemas, `get_execution_scope`, `list_servers` with structured content.
- **Elicitation, live:** in those four combinations a real security-group deletion was asked about, declined
  (`confirmation_declined`, group still present) and then approved (group deleted); each question named the group.
- **Stateless HTTP with a `2025-11-25` client:** no back channel, so nobody is asked. Without
  `require_elicitation` the deletion ran with the warning; with it, `policy_denied` and the group remained. This
  is the designed fallback, previously untested; `OPENSTACK_MCP_HTTP_STATELESS` now sets the mode.
- **Found and fixed:** the cleanup sweep had never matched the tests' resources (pytest loaded the integration
  conftest twice, as two modules with different random prefixes); earlier runs were clean only because each test
  cleans up after itself. Two security groups left by the `require_elicitation` case were deleted by hand. After
  the fix the sweep removed that case's group, and an admin listing of the test project showed only `default`.
- **Not covered:** any MCP client application in that run; the SDK's client is not one (see the Claude Code run above).

**2026-12-09, partial, first run.** Source: commit `fcbc9da` plus the working tree of that change (the fixes below),
run from the workstation with `tests/integration`.

- **Cloud:** kolla-ansible all-in-one, OpenStack **2026.2**, Rocky Linux 10.2 base images, one compute host, plain
  HTTP (`OPENSTACK_MCP_IT_ALLOW_INSECURE=true`). Catalog: Keystone, Nova, Neutron, Glance, Placement. No Cinder,
  Heat, Octavia or any other service, so their tools were only seen answering `unsupported`.
- **Credentials:** a member user in a project created for the run; the kolla admin credential only to set that
  up and for the admin-listing check. Nothing outside that project was changed.
- **Result:** 6/7 passed, 1 skipped (volume lifecycle: no block-storage service). A first run on `fcbc9da` itself
  had 5 passed, 2 failed, 1 error: the `get_compute_usage` bug below, and two harness defects (the volume test and
  the cleanup sweep assumed Cinder).
- **Read tools, member credential** (37 argument-free tools, unique): 19 answered without error, 4 `forbidden`
  (`list_projects`, `list_users`, `list_role_assignments`, `list_resource_providers`: admin-only by policy),
  14 `unsupported` (service not deployed). Answering without error includes empty lists.
- **`list_resources`, member credential** (78 resource types): 17 without error, 15 `forbidden` (admin-only
  Keystone, Nova and Placement types), 46 `unsupported`.
- **Write paths exercised and confirmed by final state:** `create_network`, `network.subnet.create`,
  `network.router.create`, `network.router.add_interface`, the `network.router.remove_interface` preview and
  execution, `network.router.delete`, `network.subnet.delete`, `network.network.delete` (then `get_network` is
  `not_found`); `network.security_group.create`, `create_security_group_rule` and `delete_security_group_rule`
  through the token, `network.security_group.delete`; `create_server` with `wait=true` on CirrOS and `m1.tiny`,
  `server_action` stop (confirmed) and start, `get_server_console_output`, `delete_server` preview and confirmed
  execution with `wait=true`; one confirmation token refused on second use.
- **Admin listings:** with the admin credential, port, security group and router listings contained only the
  call's project.
- **Cleanup:** the sweep reported nothing left; an admin listing of the test project afterwards showed no
  servers, networks, routers, ports or floating IPs, only the project's automatic `default` security group.
- **Found and fixed:** `get_compute_usage` failed with Nova's `400 Invalid datetime string`, because openstacksdk
  sends `isoformat()` of an aware datetime (`+00:00`), which `os-simple-tenant-usage` rejects; it now sends naive
  UTC. Results now echo the region the connection actually uses (from `clouds.yaml`) instead of `null`, and error
  results echo the authenticated project like successful ones. *Correction, 2026-12-09:* that held only for errors
  raised outside the handler; errors raised by a handler still showed `project_id: null` until the Heat scope
  change below fixed it.
- **Not covered:** Cinder and every extended service; any other release; the MCP transport (calls went through
  the executor directly); any real MCP client.

## Foundation (Phase 2)

| Component | Status | Evidence / notes |
|---|---|---|
| Settings (env + YAML), cloud profiles, validation without echoing values | Unit Tested, Documented | `tests/unit/test_settings.py`, [configuration](configuration.md) |
| Scope resolution and allowlists (cloud, region, project) | Unit Tested | `tests/unit/test_scope_and_pagination.py` |
| Connection manager: clouds.yaml / `OS_*`, per-scope cache, post-auth project check | Unit Tested | Fake Keystone in `tests/unit/test_context_tools.py`; real loader in `tests/security/test_transport_security.py` |
| TLS policy: refuse `http://` auth URL and `verify: false` unless `allow_insecure` | Unit Tested | `tests/security/test_transport_security.py` |
| Error normalization and sanitizing | Unit Tested | `tests/unit/test_errors.py`. Quota detection uses message heuristics; live fault bodies not yet compared |
| Bounded pagination (`limit+1`), page envelope | Unit Tested | `test_list_servers_is_bounded_and_allowlisted` (marker paging, page size sent) |
| Policy engine, registration-time gating, executor re-check | Unit Tested | `tests/unit/test_executor.py` |
| Confirmation tokens (HMAC, single use, bound to tool, args, scope; TTL) | Unit Tested | `tests/security/test_confirmation.py` |
| Dry-run previews | Unit Tested | `test_dry_run_sends_nothing`, executor tests |
| Per-call risk for dispatcher tools (`server_action`, `execute_service_operation`) | Unit Tested | `test_low_action_runs_without_confirmation`, `test_high_action_needs_confirmation`, `test_call_risk_never_exceeds_ceiling` |
| Project ownership check on reads and writes by ID | Unit Tested | `test_get_server_in_other_project_is_denied`, `test_delete_of_other_project_server_is_denied_before_preview` (both fail when the check is disabled) |
| Audit events for writes | Unit Tested | `tests/unit/test_executor.py::test_audit_events` |
| Logging to stderr, SDK loggers capped, redaction filter | Unit Tested | `tests/security/test_logging.py` |
| Worker-thread execution with limiter, per-scope semaphore, call deadline | Unit Tested | Timeout path tested. The concurrency limit is not stress-tested |
| Response size cap (fails, never truncates) | Unit Tested | `test_response_size_cap` |
| MCP low-level server, strict schemas, annotations, structured output | Unit Tested | `tests/mcp/test_protocol.py`, both protocol eras (`2025-11-25` handshake, `2026-07-28` stateless) |
| stdio transport | Unit Tested | `tests/mcp/test_transports.py` (subprocess) |
| Streamable HTTP + static bearer + Host check | Unit Tested | `tests/mcp/test_transports.py` (subprocess, loopback) |
| Elicitation-based confirmation | Unit Tested; **live partial** (2026-12-09: real security-group deletion declined and approved over stdio and HTTP in both protocol eras, stateless fallback and `require_elicitation` refusal; SDK client, no client application) | `tests/mcp/test_elicitation.py`: in-process clients on `2025-11-25` (`elicitation/create`) and `2026-07-28` (`InputRequiredResult`); approve, decline, cancel, `approve: false`, no capability (warning), `require_elicitation`, previews never ask. Stateless-HTTP fallback (no back-channel) **not tested**; **no real client checked** (Claude Code, Claude Desktop) |
| OAuth 2.1 resource-server mode for HTTP | Planned | Phase 6 |
| Resources and prompts | Planned | Phase 3–6 |
| Long-running operation polling (`wait=true`) | Unit Tested (Nova) | `test_wait_polls_until_target_state`. Bounded by `wait_timeout_seconds` and the call deadline. No MCP progress notifications yet |
| Rate limiting | Unit Tested | `tests/unit/test_ratelimit.py`: 60-second sliding windows for all calls (process-wide) and executed writes (per cloud); refused before OpenStack, before asking the human and without spending the confirmation token; previews and dry runs are not writes. Per process only: several server processes each count separately |
| Input fuzzing | Unit Tested | `tests/security/test_input_fuzzing.py`: seeded, schema-driven arguments for all 76 tools (12 rounds each, at most one hostile field per round: traversal, URLs, `?#`, shell metacharacters, CR/LF, NUL, 5,000-character strings, wrong types, unknown fields). Checks: no exception escapes, no `internal` error, requests only to catalog hosts, no dot-segments or CR/LF in request paths, no mutating request from a HIGH tool without a token. About a quarter of calls reach the fake cloud; HIGH tools execute only where a target exists (volumes, servers, networks), so the last check covers few of them. Found and fixed: CR/LF and other control characters were accepted in names and IDs (percent-encoded, never sent raw), and a non-JSON OpenStack response was reported as `internal` |

## API specs (Phase 5)

| Component | Status | Evidence / notes |
|---|---|---|
| Pinned codegenerator spec build and derived operation index | Implemented | `scripts/openapi/pin.json`, `index.json` (15 services, 2,030 operations), `build_index.py`. Rebuilt from the pinned archive with a matching SHA-256 |
| Declared REST calls validated against the specs | Unit Tested | `tests/unit/test_openapi.py`: all 13 Watcher calls exist, are not deprecated and use a microversion in range; Watcher list filters are spec query parameters. Aodh, CloudKitty, Zun and Blazar have **no published spec**; checked by hand only. Mutations (wrong path, wrong filter, too-new microversion) fail the test |
| Coverage report | Implemented | `scripts/openapi/coverage.py`. Path-level only for declared REST calls; counts only for SDK-backed services |
| Microversion-specific operations beyond the SDK's maxima | Analysed; deferred | Against the pinned specs, no Nova, Cinder, Ironic, Placement or Glance operation path needs a microversion above openstacksdk 4.26's maxima (newer microversions change fields, not paths). Manila has 25 such operations (2.86–2.94: QoS types, `ensure-shares`, access-rule update; SDK max 2.82). Not worth opening declared REST to SDK-backed services yet |

## Tools

| Tool | Risk | Status |
|---|---|---|
| `list_clouds` | read | Unit Tested |
| `get_execution_scope` | read | Unit Tested (fake Keystone) |
| `get_openstack_catalog` | read | Unit Tested (fake catalog) |
| `get_service_capabilities` | read | Unit Tested (fake catalog). `probe=true` path only tested indirectly |
| `get_api_versions` | read | Unit Tested (fake Nova version document). Neutron extension listing not tested |
| `list_resource_types`, `list_operations` | read | Unit Tested |
| `list_resources`, `get_resource` | read | Unit Tested (mocked Nova, Designate, Octavia, Swift): filter validation, parent requirement for both |
| `execute_service_operation` | per operation | Unit Tested (mocked Nova and Keystone): parameter validation, preview and confirmation |
| `list_servers`, `get_server`, `list_flavors`, `list_keypairs` | read | `list_servers` and `get_server` Unit Tested; `list_flavors` and `list_keypairs` share the tested code path but have no own test |
| `get_server_console_output`, `get_server_diagnostics`, `get_compute_quotas`, `get_compute_usage` | read | Implemented; **no tests yet** |
| `create_server`, `create_server_snapshot` | medium | `create_server` argument validation tested; request bodies **not yet tested** |
| `delete_server` | high | Unit Tested: preview with dependencies, token, single use, request sent |
| `resize_server`, `rebuild_server` | high | Implemented; **no tests yet** |
| `server_action` | per action | Unit Tested: start, lock, reboot, policy-filtered enum. Other actions share the code path |
| `list_projects`, `get_project`, `list_role_assignments` | read | Implemented; **no own tests** (generic path tested) |
| `list_users` | read | Unit Tested (password field never returned) |
| `grant_project_role`, `revoke_project_role` | high | `grant_project_role` Unit Tested (allowlist, preview, token, request URL); revoke shares the code |
| `list_ports`, `list_networks`, `list_images`, `get_image` | read | Unit Tested (project pinning, visibility, foreign private images, no storage locations) |
| `list_subnets`, `list_routers`, `list_floating_ips`, `list_security_groups`, `get_network`, `get_volume`, `list_volumes`, `list_volume_snapshots`, `list_volume_types`, `list_resource_providers` | read | Implemented; share the tested list/get code path but have **no own tests** |
| `get_resource_quotas` | read | Unit Tested (compute, network, block storage; one service failing is reported in its section) |
| `create_security_group_rule` | high | Unit Tested: open-ingress warning, preview, token, request body |
| `associate_floating_ip` | high | Unit Tested: foreign port refused before any change |
| `delete_volume` | high | Unit Tested: preview with attachments and snapshots, token, request sent |
| `create_volume`, `extend_volume` | medium | Argument checks Unit Tested; request bodies **not yet tested** |
| `create_network`, `create_floating_ip`, `disassociate_floating_ip`, `delete_security_group_rule`, `delete_image`, `create_volume_snapshot`, `attach_volume`, `detach_volume` | per tool | Implemented; **no own tests yet** |
| `list_load_balancers`, `list_dns_recordsets`, `get_stack`, `list_objects` | read | Unit Tested (project pinning, foreign zone refused, no stack parameters or outputs, metadata only) |
| `get_load_balancer`, `list_dns_zones`, `list_stacks`, `list_stack_events`, `list_containers` | read | Implemented; share the tested list/get code path but have **no own tests** |
| Octavia, Designate, Heat and Swift operations through `execute_service_operation` | per operation | Tested: `load_balancer.create` and `.delete` (with `wait` until gone; floating IPs unknown when Neutron is unreadable), `listener.create` (validation; `wait` to ACTIVE, ERROR as `conflict`, accepted without `wait`), `listener.delete` (preview), `pool.create` (foreign listener or load balancer refused), `pool.delete` (member count), `member.create` (subnet network check), `member.delete` (foreign pool or member refused; `wait`), `health_monitor.create` (fields, validation) and `.delete` (`wait`), every Designate operation (zone create and delete; record set create, update and delete; names at and below the apex), `stack.create` (preview), `container.delete`, `object.delete` (validation, preview target). Others **no own tests yet** |
| `list_baremetal_nodes`, `get_baremetal_node` | read | Unit Tested: field allowlist sent, no credentials returned |
| `list_secrets`, `list_shares`, `list_share_export_locations`, `list_coe_clusters` | read | Implemented; share the tested list code path (secret metadata and access rules are tested through `get_resource` and `list_resources`) but have **no own tests** |
| `list_workflow_executions`, `list_ha_notifications` | read | Unit Tested: no inputs, outputs or payloads returned |
| `list_database_instances` | read | Implemented; shares the tested list code path; **no own test** (Trove users and the delete preview are tested) |
| Every advertised list filter and project pin | — | Unit Tested: `tests/unit/test_query_filters.py` sets every filter of every resource with openstacksdk made strict, and a guard test proves a planted unknown key is caught (Placement traits use their own list and are checked by their query mapping) |

## Release engineering (Phase 8)

| Item | Status | Evidence |
|---|---|---|
| Python package (wheel, sdist) | Implemented; nothing published | `uv build`: wheel holds the package, `py.typed` and `server_instructions.md`; installed into a clean virtualenv, it served 54 tools over stdio. No project URLs or authors in the metadata yet (repository location undecided) |
| Container image | Implemented; nothing published | `Dockerfile`: uv multi-stage build, bases pinned by digest and brought up to date with `apt-get upgrade` at build time (builds on different days may differ in OS package versions), uid 10001, pip removed, 226 MB. Checked 2026-12-09: MCP over stdio with `--read-only --cap-drop ALL --security-opt no-new-privileges --network none`; against the kolla-ansible 2026.2 VM with `--network host`, `get_execution_scope`, `list_images` and `list_networks` succeeded as the file owner's uid; as uid 10001 a mode-600 `clouds.yaml` was unreadable (now warned at startup). `docker stop` exits 0 in 0.1 s (stdio) and 0.5 s (HTTP) |
| Image vulnerabilities | Checked; no fixable HIGH or CRITICAL | Trivy 0.77.0, 2026-12-09, HIGH and CRITICAL: no CRITICAL; Python packages clean after removing pip (its vendored urllib3 and msgpack had 5 HIGH); Debian 13.8: 56 HIGH in the pinned base, of which the 9 with fixes (glibc `deb13u6`, OpenSSL 3.5.10, zstd) are fixed by the build's `apt-get upgrade`; 47 remain, none with an upstream fix. No secrets |
| Claude Desktop bundle | Implemented; **not packed or installed yet** | `mcpb/manifest.json` (MCPB 0.4, `uv` server type; options: `clouds.yaml` file, cloud name, read-only default on, maximum risk default `read`) and `scripts/release/build_mcpb.sh` (pinned `@anthropic-ai/mcpb@2.1.2`). Checked 2026-12-09: `tests/unit/test_mcpb_manifest.py` (version matches the package, every option used and defaulted, defaults load as read-only settings); the manifest's exact launch command, run from a staged copy of the bundle's files, built the environment from `uv.lock` and served 54 read-only tools. The pack step (`npx`) has not been run, and no Claude Desktop install was tried |
| Multi-arch image, signing, SBOM | Planned | |
| PyPI trusted publishing, MCP Registry `server.json`, bundle publishing | Planned | The repository stays local for now (decided 2026-12-09); distribution name `openstack-mcp` (free on PyPI on 2026-12-09) |

## OpenStack services

`get_service_capabilities` computes support levels from the registry, not from a table. A service with registered
reads and operations reports `supported`, Placement (reads only) `partial`, and every other service
`not_implemented`. `supported` means the adapter exists, not that it was tested live.

| Service | Status |
|---|---|
| Keystone | Unit Tested against mocked responses; **live partial** (2026-12-09: argument-free reads and scope only, member credential). 11 resource types, 17 operations. The server's own user is recognised by the ID Keystone resolves. See [identity](services/identity.md) |
| Nova | Unit Tested against mocked responses, including the ownership of boot sources, attached volumes and security groups; **live partial** (2026-12-09, before those checks were added: server create, stop, start, console output, delete; usage, quotas, flavors, keypairs). 12 resource types, 33 operations. See [compute](services/compute.md) |
| Neutron | Unit Tested against mocked responses (including ownership of the network for new ports, of the router for gateway changes re-checked at execution, and of floating IPs and ports for association and allocation; every operation's preview and request body); **live partial** (2026-12-09: network, subnet, router, interface, security group and rule lifecycles). 9 resource types, 20 operations. Listings pinned to the project. See [network](services/network.md) |
| Glance | Unit Tested against mocked responses; **live partial** (2026-12-09: image listing only). 1 resource type, 7 operations. Foreign private images filtered; URL import checks the offered methods and the import response. See [image](services/image.md) |
| Cinder | Unit Tested (every operation; volumes from foreign snapshots or volumes refused; restore over a foreign volume refused at preview and execution; `wait` for create, extend and delete, `error` as `conflict`; retype; backup delete preview) against mocked responses; **live unverified**. 4 resource types, 10 operations. See [block storage](services/block_storage.md) |
| Placement | Unit Tested (usage listing only) against mocked responses; **live partial** (2026-12-09: listings `forbidden` for a member, as expected; nothing else checked). 5 resource types, read-only. See [placement](services/placement.md) |
| Octavia | Unit Tested (list pinning, delete preview, ownership of members, pools' parents, default pools and listeners, VIP and member subnet network checks, CIDR validation, waiting for the load balancer) against mocked responses; **live unverified**. 5 resource types, 10 operations. See [load balancer](services/load_balancer.md) |
| Designate | Unit Tested (every operation: zone boundary label by label, previews, foreign zones, requests sent) against mocked responses; **live unverified**. 2 resource types, 5 operations. See [DNS](services/dns.md) |
| Heat | Unit Tested (no parameters or outputs returned, template screening including `OS::Glance::WebImage` and nested-stack contexts, create with `wait` and preview, suspend, resume and check; ownership from `OS::project_id` for show, resources, events and every operation, re-checked at execution; other projects' rows dropped from admin lists; delete with `wait` until gone or `DELETE_FAILED`) against mocked responses; **live unverified**. 3 resource types, 5 operations. See [orchestration](services/orchestration.md) |
| Swift | Unit Tested (every operation: name validation, metadata-only listing, container creation, delete previews and requests, ACL shown, object reads by parent) against mocked responses; **live unverified**. 2 resource types, 3 operations. See [object storage](services/object_store.md) |
| Barbican | Unit Tested (payload never requested, consumer warning, fallback without the consumer API, references reduced to IDs, deletions) against mocked responses; admin credentials can read other projects' secret metadata by ID (no owner field); **live unverified**. 3 resource types, 2 operations. See [key manager](services/key_manager.md) |
| Manila | Unit Tested (no access keys, open-grant warning, per-share snapshot count, no shrink, snapshot owner from the parent share, share sources and revoked rules checked) against mocked responses; **live unverified**. 5 resource types, 7 operations. See [shared file systems](services/shared_file_system.md) |
| Ironic | Unit Tested (field allowlist sent on every node read, maintenance changes included; no credentials returned; power-off warning; power waits) against mocked responses; **live unverified**. 2 resource types, 3 operations. See [bare metal](services/baremetal.md) |
| Magnum | Unit Tested (every operation: no proxy settings, shrink warning, foreign clusters, requests sent) against mocked responses; **live unverified**. 2 resource types, 3 operations. See [container infrastructure](services/container_infra.md) |
| Trove | Unit Tested (no user passwords, delete preview; owner from admin-only `tenant_id` checked on get, databases/users parent and delete) against mocked responses; **live unverified**. 4 resource types, 1 operation. See [database](services/database.md) |
| Masakari | Unit Tested (no notification payload, UUIDs as IDs, host maintenance on and off) against mocked responses; **live unverified**. 3 resource types, 2 operations; no server-side markers. See [instance HA](services/instance_ha.md) |
| Cyborg | Implemented, read-only; **no own tests** (it has no filters, so the query checks do not cover it either), **live unverified**. 4 resource types. See [accelerator](services/accelerator.md) |
| Mistral | Unit Tested (no inputs, outputs or parameters; execution owner checked on get and list) against mocked responses; **live unverified**. 3 resource types, read-only. See [workflow](services/workflow.md) |
| Zaqar | Unit Tested (subscriber scheme only) against mocked responses; **live unverified**. 2 resource types, read-only. See [messaging](services/message.md) |
| Declared REST layer | Unit Tested (one-segment values, checked declarations, explicit major version on unversioned and versioned catalog entries, missing version refused, HTTP errors raised, unexpected shapes refused) against mocked responses through the real openstacksdk session; **live unverified**. `tests/unit/test_rest.py`. See [declared REST calls](services/README.md#declared-rest-calls) |
| Aodh | Unit Tested (project pinned in the query, no actions or rules, history ownership, marker, delete after confirmation, foreign alarm refused) against mocked responses; **live unverified**. 2 resource types, 1 operation. See [alarm](services/alarm.md) |
| Watcher | Unit Tested (microversion header, UUIDs as IDs, cancel of a running plan, finished plan refused) against mocked responses; **live unverified**. 6 resource types, 1 operation; goals, strategies, templates and actions have **no own read test**. See [resource optimization](services/resource_optimization.md) |
| CloudKitty | Unit Tested (summary pinned to the project, missing v2 reported as unsupported, module field mapping) against mocked responses; **live unverified**. 2 resource types, read-only. See [rating](services/rating.md) |
| Zun | Unit Tested (no environment, command, labels or registry; microversion; stop; delete with preview; foreign container refused) against mocked responses; **live unverified**. 2 resource types, 3 operations; capsules, start and delete execution have **no own test**. See [application container](services/application_container.md) |
| Blazar | Unit Tested (other projects' leases dropped, no trust ID, active-lease warning) against mocked responses; **live unverified**. 2 resource types, 1 operation; hosts and delete execution have **no own test**. See [reservation](services/reservation.md) |
| Tacker, Freezer, Adjutant | Deferred: see [deferred services](services/README.md#deferred-services) |
| Senlin, Monasca and other retired projects | Not planned (retired upstream; see the [capability matrix](research/openstack-capability-matrix.md)) |
