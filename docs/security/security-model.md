# Security model

## Assets

- OpenStack credentials: passwords, application-credential secrets, tokens, CA material.
- Infrastructure in every reachable cloud and project.
- Secret data held by services: Barbican payloads, keypair private keys, rescue and admin passwords, Cinder `connection_info`, Heat parameters marked hidden.
- The audit trail.

## Trust boundaries and threats

| Boundary | Threat | Control |
|---|---|---|
| Model → server (tool arguments) | Prompt-injected or hallucinated destructive call | Read-only default; risk tiers; tools above policy not registered; HIGH needs preview + token (+ elicitation where supported); no bulk-by-substring operations; strict schemas with enums |
| Model → server | Scope escape (other project, cloud or region; resource ID from another project) | Scope enums from allowlists; explicit scope echoed in every result; ownership check on project-owned resources; post-auth `current_project_id` check; separate `Connection` per scope |
| Model → server | Runaway loop: many calls or writes in a short time | Sliding one-minute limits on tool calls (process-wide) and executed writes (per cloud), checked before OpenStack, before elicitation and before the confirmation token is spent; configurable, `0` disables |
| Model → server | Server-side request forgery, arbitrary URLs, shell | No path or shell parameters anywhere; declared REST operations only; the one URL parameter, Glance web-download import (MEDIUM), is disabled unless the profile sets `policy.allow_url_import`, and takes only `https` URLs with a host name and no credentials. Heat templates may not use `get_file`, template URLs, `OS::Glance::WebImage`, or a nested-stack `context` (another region or cloud) |
| Server → model (results) | Secret disclosure | Output **field allowlists** (never denylists); secret-bearing fields never modelled; Barbican payloads, private keys and admin passwords never returned; size cap |
| Server → logs | Credential leakage | Logs go to stderr only; SDK and keystoneauth loggers capped at WARNING with a redaction filter (tokens, `X-Auth-Token`, `password`, `secret`, `application_credential_secret`); config errors never echo values |
| Client → server (HTTP) | Unauthenticated access, DNS rebinding | Loopback bind by default; non-loopback requires a bearer token (constant-time compared, from env or file); allowed Host/Origin lists; TLS terminated by a reverse proxy or uvicorn certs; no token passthrough to OpenStack |
| Server → OpenStack | MITM | TLS verification on; `verify: false` or `http://` auth URL refused unless the profile sets `allow_insecure: true` |
| Server → OpenStack | Privilege beyond intent | Keystone RBAC is the real boundary: use a least-privilege role (reader, or member with an application credential restricted by access rules). This server's policy is defence in depth, **not** a replacement |

## Authorization layers (all must pass)

1. **Registration:** the tool exists only if its risk is at or below the profile's `max_risk`.
2. **Executor policy:** re-checks mode, risk, toolset and scope allowlists on every call.
3. **Ownership:** for project-owned resources, the fetched resource's `project_id` must equal the scope's project.
4. **Confirmation:** HIGH operations need a valid single-use token from a preview of the *same* tool, arguments and scope,
   and, when the client supports elicitation, the human's approval (see below).
5. **OpenStack policy:** Keystone and oslo.policy decide. A 403 is reported as `forbidden` and is never worked around.

## Confirmation tokens

- HMAC-SHA256 over the tool name, canonical JSON arguments (excluding the token), scope, expiry and a nonce.
- The key is random per process, so tokens do not survive a restart.
- Single use: nonces are kept in memory until expiry.
- Default TTL: 300 s.
- A token proves only that this server produced a preview for exactly this call. It does **not** prove human approval. Human approval comes from MCP elicitation, when the client supports it, or from the client's own tool-approval prompt, which `destructiveHint=true` encourages.

## Human approval through elicitation

- When a confirmed HIGH call arrives (valid token, not a dry run) and the client declared form elicitation, the server
  asks before executing: tool, title, risk, cloud, region, project and arguments, with one boolean `approve` field.
  - Protocol `2025-11-25` and earlier: an `elicitation/create` request during the call.
  - Protocol `2026-07-28`: the call returns `InputRequiredResult`; the client asks and repeats the call with the
    answer. The answer's key is derived from the token, so an answer to one call does not approve another.
- The token is checked first and spent only once a decision is made. Decline, cancel or `approve: false` spends it and
  returns `confirmation_declined`; nothing changes. Previews, dry runs, reads and lower-risk calls never ask.
- When the client cannot ask (no elicitation capability, or no channel back to it, as on stateless HTTP in the
  handshake era), the token alone counts and the result carries a warning saying so. Set `require_elicitation: true`
  in a profile's policy (`OPENSTACK_MCP_REQUIRE_ELICITATION=true`) to refuse such calls with `policy_denied` instead.
- HTTP is stateless by default, so clients on `2025-11-25` or earlier are **not asked** over HTTP: the token alone
  counts. Set `OPENSTACK_MCP_HTTP_STATELESS=false` to keep sessions and ask them, or `require_elicitation` to refuse.
  `2026-07-28` clients are asked in both modes. Verified live on 2026-12-09.
- Elicitation reaches a human only if the client shows the question to one. The MCP specification lets clients answer
  on their own, so this raises the bar but does not prove a human decided.

## Audit events

- Every LOW, MEDIUM or HIGH call emits one JSON event. Fields:
  - time;
  - tool and operation;
  - risk;
  - scope (cloud, region, project ID);
  - target resource IDs;
  - argument **names** (values only where allowlisted as non-sensitive);
  - outcome (`previewed`, `denied`, `succeeded`, `failed` plus category);
  - OpenStack request ID;
  - duration.
- Events go to the `openstack_mcp.audit` logger, which is enabled at INFO by default and independent of the application log level. Output goes to stderr, or to a file named by `OPENSTACK_MCP_AUDIT_FILE`.
- READ calls are audited only when `OPENSTACK_MCP_AUDIT_READS=true`.

## Multi-tenancy

- One process serves one operator identity per cloud profile. Clients of the same HTTP server share that identity's authority, so run separate instances per tenant when tenants must not share authority.
- Per-request end-user credentials (token exchange or OAuth delegation) are **not implemented**. The MCP authorization spec forbids passing a client's MCP token through to downstream services. Delegated identity would need Keystone federation and token exchange; this is listed as future work, not claimed.

## Residual risks

- A model given write access can still do harm within policy. Keep `max_risk` low and use least-privilege Keystone roles.
- Sanitized OpenStack fault messages may reveal internal hostnames.
- Ownership checks compare a resource's owner field with the call's project and pass when the resource has no
  owner field. Single gets refuse other projects' resources, and generic lists drop their rows with a warning, for
  every resource type that declares an owner attribute. With an admin credential, a service that returns other
  projects' resources is kept in scope only if its adapter finds owner data: Heat (`OS::project_id`, list
  `project`), Trove (`tenant_id`), Mistral executions (`project_id`) and Manila snapshots (the parent share's owner, because
  `project_id` needs microversion 2.17, which openstacksdk does not request) needed service-specific sources. Known
  gap: Barbican returns any secret's metadata (not payload) to an admin by ID with no owner field to check. Zaqar is
  pinned by openstacksdk's `X-PROJECT-ID` header (the token's project); Masakari records have no project owner.
  Prefer member credentials; an admin credential widens what a missed check can reach.
- Rate limits are per process: several server processes against one cloud each allow the full rate.
- Without elicitation, confirmation depends on the client's approval UX. With it, it depends on the client showing
  the question to a human rather than answering it automatically.
- openstacksdk thread-safety of a shared `Connection` is not documented upstream. It is mitigated by per-scope concurrency limits.
