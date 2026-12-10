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

- Key Manager (Barbican) adapter: secret, container and order metadata; secret and container deletion. Payloads
  are never requested.
- Shared File Systems (Manila) adapter: 5 resource types and 7 operations. Access keys are never returned and
  granting access is high risk.
- Bare Metal (Ironic) adapter: nodes and ports read with a field allowlist, power and maintenance operations. No
  provisioning actions.
- Container Infrastructure (Magnum) adapter: clusters and templates; create, resize and delete clusters.
- Read tools `list_secrets`, `list_shares`, `list_share_export_locations`, `list_baremetal_nodes`,
  `get_baremetal_node`, `list_coe_clusters`.
- **Security fix (Mistral):** with an admin credential, executions of other projects could be read by ID and were
  listed (Mistral skips its project filter for admins). openstacksdk drops the execution's `project_id`; it is now
  kept, returned and checked.
- Documented: Barbican returns other projects' secret metadata (never the payload) to an admin credential by ID,
  with no owner field the server could check.
- **Security fix (lists):** generic lists now drop rows owned by other projects, with a warning, for every resource
  type with an owner attribute, matching what single gets already refused. Covers APIs that list every project to
  an admin credential.
- **Security fix (Trove):** with an admin credential, database instances of other projects could be read, their
  databases and users listed, and deleted: Trove skips its tenant check for admins and openstacksdk drops the
  admin-only `tenant_id`. It is now kept and checked. The database docs wrongly said no owner was available.
- **Security fix (Heat):** with an admin credential, stack tools could read and change other projects' stacks:
  Heat does not scope admins by ID, and an admin's stack list covers every project. Stacks are now checked against
  their `OS::project_id` (show, resources, events, every operation, again at execution), and other projects' rows
  are dropped from lists. Member credentials were never affected (Heat scopes them).
- Error results raised by a tool's handler now report the authenticated project; an earlier entry claimed this for
  all errors, but it held only for errors outside the handler.
- Tests for Keystone operations: self-protection by resolved ID, project previews and allowlist, user, project and
  group changes, group membership, role grants for groups and inherited grants, application credential deletion.
  Coverage: Keystone 74% -> 99%.
- Tests for Neutron operations: network create with tags and delete preview, subnet create (IP version, network
  owner, gateway, DNS) and delete preview, port delete previews, router create, delete preview, interfaces and
  gateway clearing, floating IP association previews, disassociation and release, security groups and rules
  (open-port warning, two remotes, foreign rules). No behaviour change. Coverage: Neutron 74% -> 96%.
- Tests for Ironic operations: power waits (the resulting state per target, `last_error` as `conflict`, accepted
  without wait), maintenance on and off without unfiltered node reads, protected-node preview.
  Coverage: Ironic 77% -> 98%.
- Tests for Designate operations: zone create and delete (record-set count, foreign zone), record names at and below
  the zone apex, record data validation, the existing-set preview, update and delete requests, and record set reads
  with their zone. Coverage: Designate 77% -> 100%.
- Tests for Nova operations: boot sources and their owners, volume attachment, security groups, deletion with
  `wait`, resize, rebuild, rescue, migration, snapshots, metadata, console URLs, key pairs and server groups.
  Coverage: Nova 79% -> 97%.
- Tests for Magnum and Octavia operations: cluster create, resize and delete; member subnets, listener default
  pools, pool parents, VIP subnets, listener and pool deletion previews, health monitor creation and validation.
  Coverage: Magnum 82% -> 100%, Octavia 82% -> 90%.
- Tests for Heat and Barbican operations: stack create and delete with `wait` (failures as `conflict`), delete
  previews, suspend, resume and check, foreign stacks; Barbican container and order references reduced to IDs,
  secret and container deletion. Coverage: Heat 83% -> 94%, Barbican 83% -> 100%.
- Tests for Cinder and Swift operations: volume update, extension, delete previews (attachments, snapshots, boot),
  snapshots, backup creation, restore into a new volume and deletion; container listing, creation and deletion,
  object deletion and sizes. No behaviour change. Coverage: Cinder 86% -> 96%, Swift 88% -> 94%.
- Tests for error mapping, log redaction and elicitation approval edges: the rest of the HTTP status table (405, 406
  and 501 as `unsupported`, 412, 413, 422, 408, 502, other 5xx, unknown codes), quota words counting only for quota
  statuses, keystoneauth HTTP errors with status and request ID, a malformed log record still redacted, the approval
  message capped at 600 characters, approval only on `accept` with `approve: true` (a decline that carries
  `approve: true` is declined), no back channel and URL-only elicitation as `unavailable`, duplicate tool names, and
  enum restriction of plain and missing schema properties. No behaviour change. Coverage: errors 92% -> 100%,
  redaction 93% -> 100%, MCP server 93% -> 99%.
- Tests for the remaining Octavia paths: pool creation on a load balancer or on a listener (the load balancer to
  wait for taken from the pool or, failing that, from the listener), a pool needs a parent, pool reads list their load
  balancer and listener IDs, members without a subnet, VIP address, VIP and CIDR input checks, timeouts reported as
  `accepted` with a warning, the cascade line and VIP-port guard in the delete preview, and a listener without a
  default pool. No behaviour change. A whole-suite check found no other test that passes only because its operation
  is above the test's risk level. Coverage: Octavia 90% -> 99%, total 95% -> 96%.
- Tests for discovery: catalog endpoints filtered by region (endpoints without a region kept, the old `region`
  key read, services left without endpoints dropped, sorted by official type), version formatting and the `LATEST`
  sentinel, and each endpoint failure as `not_in_catalog`, `unauthorized` or `unreachable`. No behaviour change.
  Coverage: discovery 87% -> 100%.
- Tests for settings edge cases: project IDs (UUID form, case-insensitive duplicates, at most 100), default region
  and default cloud must exist, `OS_REGION_NAME` as fallback region, unreadable, invalid, non-mapping and empty config
  files, bearer-token file errors and precedence over the variable, loopback hosts without a token, HTTP lists and
  path, limit consistency, and error messages that show neither values nor file paths. No behaviour change.
  Coverage: settings 85% -> 99%, total 94% -> 95%.
- Tests for the connection manager, policy engine and audit log: the post-auth project check (not cached on
  failure), one base connection per cloud and region shared by project scopes, `close_all`, named clouds unaffected
  by `OS_*` credential variables (openstacksdk 4.26 also keeps those apart, so this guards the result), the secure
  file and `interface`, registration by the most permissive profile and per-call checks by the call's own profile,
  audit to a file or stderr (never stdout) with one handler and no propagation. No behaviour change. Coverage:
  connection 81% -> 100%, policy 84% -> 100%, audit 67% -> 100%.
- Tests for Zun container deletion and Masakari host maintenance. No behaviour change. Coverage: Zun 94% -> 100%,
  Masakari 92% -> 100%.
- Tests for Manila operations: snapshot owners, share sources, waiting for create and extend (`error` as
  `conflict`), deletion, administrator export paths, granting and revoking access. Coverage: Manila 74% -> 99%.
- Tests for Glance operations: private-filter pinning, delete preview (protection, servers booted from the image),
  ownership of public images of other projects, update fields, visibility, protection, (de)activation and URL import.
  Coverage: Glance 69% -> 99%, total 85% -> 86%.
- Tests for Octavia and Cinder operations: waiting (to ACTIVE/available, `ERROR`/`error` as `conflict`, until
  gone), ownership of members, pool parents, volume sources and restore targets (at preview and at execution),
  previews. No behaviour change. Coverage: Octavia 69% -> 82%, Cinder 72% -> 86%, total 83% -> 85%.
- Tests for Neutron ownership checks: ports on foreign networks, gateway changes re-checked at execution, foreign
  floating IPs and ports. No behaviour change.
- Claude Desktop bundle definition (`mcpb/manifest.json`, `scripts/release/build_mcpb.sh`): MCPB 0.4 `uv` server
  that takes the user's `clouds.yaml` and cloud name, read-only by default. Not packed or published yet.
- Container image (`Dockerfile`, `.dockerignore`): uv multi-stage build, digest-pinned Python 3.13 trixie bases,
  non-root uid 10001, pip removed, read-only root filesystem supported. Not published. The build runs
  `apt-get upgrade` so Debian security fixes newer than the pinned base are included.
- Stdio mode exits promptly on SIGTERM (it was ignored as container PID 1, so `docker stop` waited 10 s and killed
  it): connections are closed, logs and the audit trail flushed, exit 0.
- A `clouds.yaml` that exists but cannot be read now produces a startup warning instead of only a later
  "credentials missing" error.
- Live client check: Claude Code 2.1.340, headless and read-only; all 54 read-only tools accepted, five called.
- Live checks through real MCP transports (stdio, Streamable HTTP) with elicitation approve and decline:
  `tests/integration/test_live_mcp.py`; 12/13 pass, 1 skipped, against the kolla-ansible 2026.2 all-in-one.
- `OPENSTACK_MCP_HTTP_STATELESS`: environment switch for stateless HTTP (default `true`). Stateless HTTP cannot ask
  `2025-11-25` clients for approval; `false` keeps sessions so they are asked.
- Fixed: the integration cleanup sweep never matched the tests' resources (two prefixes from a double import).
- First live run (partial), against a kolla-ansible 2026.2 all-in-one: 6/7 integration tests pass, 1 skipped (no
  Cinder). Recorded in `docs/implementation-status.md#live-checks`.
- Fixed: `get_compute_usage` failed on real Nova (`Invalid datetime string`); timestamps are now sent as naive UTC.
- Results report the region the connection actually uses instead of `null`, and error results report the
  authenticated project.
- Integration tests skip the volume lifecycle, and the cleanup sweep skips Cinder, when the cloud has no block storage.
- Seeded schema-driven fuzzing of every tool's arguments (`tests/security/test_input_fuzzing.py`).
- Names and IDs now reject control characters (CR, LF, NUL, ...); they were percent-encoded before, never sent raw.
- A non-JSON response from an OpenStack service is reported as `unavailable`, not `internal`.
- Rate limits as a safety net against runaway loops: tool calls per minute (default 600, process-wide) and executed
  writes per minute per cloud (default 30). Refused calls fail with `rate_limited` and a retry time, before anything
  reaches OpenStack, before the human is asked and without spending the confirmation token.
- Human approval of confirmed HIGH-risk calls through MCP elicitation (ADR-009): `elicitation/create` on handshake
  protocols, `InputRequiredResult` on `2026-07-28`. A refusal returns the new `confirmation_declined` error and spends
  the token. Clients without elicitation get the previous behaviour plus a warning, unless the profile sets
  `require_elicitation` (`OPENSTACK_MCP_REQUIRE_ELICITATION`).
- Pinned codegenerator OpenAPI build (`scripts/openapi/pin.json`) and a derived operation index of 15 services and
  2,030 operations; a test validates every declared REST call with a published spec (method, path, deprecation,
  microversion range, list query parameters) offline; `scripts/openapi/coverage.py` prints a coverage report.
- Declared REST calls for services openstacksdk has no typed resources for: fixed path templates, one-segment
  percent-encoded values and an explicit major API version per call, sent through the service's SDK proxy.
- Alarm (Aodh), Resource optimization (Watcher), Rating (CloudKitty), Application container (Zun) and Reservation
  (Blazar) adapters on declared REST calls: 14 resource types; alarm and lease deletion, action plan cancel, and
  container start, stop and delete. No webhook URLs, container environments or commands, or trust IDs are returned;
  listings are pinned or filtered to the call's project. Tacker, Freezer and Adjutant are deferred.
- Database (Trove), Instance HA (Masakari), Accelerator (Cyborg), Workflow (Mistral) and Messaging (Zaqar)
  adapters, mostly read-only: no database passwords, execution inputs or outputs, message bodies, subscriber
  addresses or notification payloads are returned. Operations: Trove instance deletion and Masakari host
  maintenance. Read tools `list_database_instances`, `list_workflow_executions`, `list_ha_notifications`.
- Tests make openstacksdk reject unknown query keys and check every advertised filter against it.

### Changed
- Tool definitions omit the per-property `title` annotations of the JSON Schemas, to keep tool listings smaller.
- `ExecutionContext.conn` is typed as openstacksdk's `Connection`, so mypy checks every SDK call. Identity and
  Image calls go through `ctx.keystone` and `ctx.glance`, which require API v3 and v2.

### Fixed
- `orchestration.stack.create` accepted templates with `OS::Glance::WebImage`, which makes Glance download a URL and
  so bypassed `policy.allow_url_import`, and `OS::Heat::Stack` resources with a `context`, which create the nested
  stack in another region, on another cloud or without TLS verification. Both are now refused.
- Octavia operations passed some referenced resources on unchecked: a member's `subnet_id`, a listener's
  `default_pool_id`, a pool's `loadbalancer_id` when `listener_id` was also given, and a load balancer's
  `vip_network_id` when `vip_subnet_id` was also given. With an administrator credential, a member could put the
  load balancer on another project's private subnet. Each is now checked like the VIP network.
- `container-infrastructure-management.cluster.resize` reported the new node count as `previous_node_count`:
  openstacksdk's `update_cluster` changes the cluster object in place. The count is now read before the update.
- `compute.server.create` passed its boot volume, ports, networks, server group and security groups to Nova
  unchecked, and `attach_volume` and `add_security_group` their volume and group. With an administrator
  credential, another project's port, volume or group could be attached to a server of this project. Each is now
  checked first: another project's resource is `scope_denied`, except shared and external networks. A security
  group given by name is looked up in the call's project only.
- `get_resource` never passed a parent, so it could not read the types that have one (`dns.recordset`,
  `load-balancer.member`, `object-store.object`, `instance-ha.host`). For a record set the request went to the zone
  collection URL with an empty ID. `get_resource` now takes an optional `parent_id`, and like `list_resources`
  requires it for these types and refuses it for others.
- Swift objects read with a HEAD request had no name: openstacksdk keeps it only as the object's ID. Reading an
  object failed with `internal`, and the `object-store.object.delete` preview named its target `<container>/None`.
- The check that a record set name lies inside its zone compared string suffixes, so `badexample.org.` passed for
  zone `example.org.`. Names are now compared label by label (the zone apex or a name below it). Record data also
  refuses the DEL character, like the other control characters.
- `baremetal.node.set_maintenance` and `unset_maintenance` used openstacksdk calls that re-read the whole node
  afterwards, so `driver_info` (BMC credentials) and `instance_info` were fetched into the server despite the field
  allowlist; they were never returned to the client. Maintenance mode is now changed with the SDK's request helper,
  and the node is re-read with the allowlist.
- The guard against disabling or deleting the user the server runs as compared the `user_id` argument as given,
  so a differently cased ID that Keystone resolves to the same user (backends that look IDs up case-insensitively)
  passed it. The user is now compared by the ID Keystone resolves. Project and user previews count up to 50 (`50+`)
  instead of reading every page.
- Manila snapshot ownership checks always passed: Manila returns a snapshot's `project_id` only from microversion
  2.17, and openstacksdk requests snapshots without one. With an admin credential, another project's snapshot could
  be read and deleted. The owner is now taken from the snapshot's share. `share.create` now also refuses another
  project's snapshot or share network, and the revoke-access preview refuses a rule of a different share instead
  of showing its grantee.
- `image.image.import_from_url` reported a rejected import as accepted: openstacksdk's `import_image` returns the
  raw response and does not raise on an HTTP error, and its `create_image` does not check it. The import response is
  now checked; on failure the queued image record is deleted, and if that fails too the error names it.
- `image.image.import_from_url` on a cloud without the web-download method left an orphaned queued image and
  returned `internal`: openstacksdk creates the record before checking the method. Glance's `/v2/info/import` is now
  checked first, and the result is `unsupported` with the offered methods; nothing is created.
- `network.router.add_interface` and `remove_interface` passed `subnet_id=` to openstacksdk, which takes `subnet=`;
  every call failed with a `TypeError`. Found by the new type checking.
- A service missing from the catalog was reported as `not_configured` ("credentials are missing or incomplete")
  because openstacksdk's `ServiceDisabledException` subclasses `ConfigException`. It is now `unsupported`.
- The Manila share deletion preview would have counted every snapshot of the project: openstacksdk silently drops
  the unknown `share_id` query key. It now filters by share locally.
