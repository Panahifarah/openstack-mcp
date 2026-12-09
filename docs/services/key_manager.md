# Key Manager (Barbican)

Status: **Unit Tested** against mocked API responses with the real openstacksdk. **Not yet tested against a live
cloud**, and not enabled in the DevStack job yet. See [implementation status](../implementation-status.md).

- API: Key Manager v1. The consumer API needs microversion 1.1.
- Adapter: `src/openstack_mcp/services/key_manager.py`; dedicated tools: `src/openstack_mcp/tools/extended.py`.
- Toolset name: `key_manager`.

## Dedicated tools

| Tool | Risk | Backed by |
|---|---|---|
| `list_secrets` | read | `key-manager.secret` |

## Resources

Read with `list_resources` / `get_resource` (`resource` = the key below) or the dedicated tools.

| Resource | Description | Get by ID | Markers | Parent (`parent_id`) | Typical role | Filters |
|---|---|---|---|---|---|---|
| `key-manager.container` | Secret containers (for example certificate bundles) of the project. | yes | yes | — | reader | — |
| `key-manager.order` | Orders (requests for Barbican to generate secrets) of the project. | yes | yes | — | reader | — |
| `key-manager.secret` | Secrets of the project: metadata only, never the payload. | yes | yes | — | reader | `name`, `secret_type`, `algorithm` |

## Operations

Run with `execute_service_operation` (`operation` = the key below, `params` = the parameters). There
are no dedicated write tools for this service, which keeps the tool listing small; `list_operations` describes each
one with its JSON Schema.

| Operation | Risk | Typical role | Parameters | Consequences shown in the preview |
|---|---|---|---|---|
| `key-manager.container.delete` | high | member | `container_id` | Services that reference the container (for example TLS listeners) break. |
| `key-manager.secret.delete` | high | member | `secret_id` | The payload is deleted permanently; anything encrypted with it cannot be decrypted again. |

## Behaviour

- **Payloads are never read.** openstacksdk's `get_secret` downloads the payload unless told otherwise; every read here
  passes `get_payload=False`, and a test fails if the payload URL is requested.
- **No secret creation or update.** A payload given to this server would pass through the model's context and the
  audit trail.
- Results carry IDs, not Barbican hrefs, so no endpoint URL is returned.
- **Previews** of a secret deletion count its registered consumers and warn when there are any. A Barbican without
  the consumer API (microversion 1.1) gives a warning that consumers are unknown instead of failing.
- Barbican lists the token's project's secrets and those shared with the user through ACLs.

## Known limitations

- **Admin credentials can read other projects' secret metadata by ID.** With `enforce_new_defaults`, Barbican's
  `secret:get` policy allows `role:admin` on any secret, and the response has no owner field, so the server cannot
  refuse it. Payloads stay out of reach (`secret:decrypt` needs an admin of the secret's own project, and the
  payload is never requested here). Lists, containers and orders are scoped by Barbican. Use member credentials.
  Source: Barbican master, `common/policies/secrets.py`, `model/repositories.py`; not checked live.
- Not live tested. No orders, ACL changes, consumer registration, secret stores or quotas as operations.
