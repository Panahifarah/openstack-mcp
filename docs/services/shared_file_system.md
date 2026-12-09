# Shared File Systems (Manila)

Status: **Unit Tested** against mocked API responses with the real openstacksdk. **Not yet tested against a live
cloud**, and not enabled in the DevStack job yet. See [implementation status](../implementation-status.md).

- API: Shared File Systems v2. openstacksdk negotiates the microversion.
- Adapter: `src/openstack_mcp/services/shared_file_system.py`; dedicated tools: `src/openstack_mcp/tools/extended.py`.
- Toolset name: `shared_file_system`.

## Dedicated tools

| Tool | Risk | Backed by |
|---|---|---|
| `list_shares`, `list_share_export_locations` | read | `shared-file-system.share`, `shared-file-system.export_location` |

## Resources

Read with `list_resources` / `get_resource` (`resource` = the key below) or the dedicated tools.

| Resource | Description | Get by ID | Markers | Parent (`parent_id`) | Typical role | Filters |
|---|---|---|---|---|---|---|
| `shared-file-system.access_rule` | Access rules of one share (who may mount it). Access keys are never returned. | no | no | `share_id` | reader | — |
| `shared-file-system.export_location` | Mount paths of one share. | no | no | `share_id` | reader | — |
| `shared-file-system.share` | Shares of the project. | yes | yes | — | reader | `name`, `status`, `share_network_id` |
| `shared-file-system.share_network` | Share networks of the project. | yes | yes | — | reader | — |
| `shared-file-system.share_snapshot` | Share snapshots of the project. | yes | yes | — | reader | — |

## Operations

Run with `execute_service_operation` (`operation` = the key below, `params` = the parameters). There
are no dedicated write tools for this service, which keeps the tool listing small; `list_operations` describes each
one with its JSON Schema.

| Operation | Risk | Typical role | Parameters | Consequences shown in the preview |
|---|---|---|---|---|
| `shared-file-system.access_rule.create` | high | member | `share_id`, `access_type`, `access_to`, `access_level` | The grantee can mount the share and read (and with rw, change) its data. |
| `shared-file-system.access_rule.delete` | high | member | `share_id`, `access_rule_id` | Clients using this rule lose access to the share. |
| `shared-file-system.share.create` | medium | member | `wait`, `share_protocol`, `size`, `name`, `description`, `share_type`, `share_network_id`, `availability_zone`, `snapshot_id` | Creates a share that consumes share quota. |
| `shared-file-system.share.delete` | high | member | `share_id` | The share and its data are deleted permanently; clients lose the mount. |
| `shared-file-system.share.extend` | medium | member | `wait`, `share_id`, `new_size` | Shares cannot be shrunk again through this server. |
| `shared-file-system.share_snapshot.create` | medium | member | `share_id`, `name`, `description` | Creates a snapshot that consumes snapshot quota. |
| `shared-file-system.share_snapshot.delete` | high | member | `share_snapshot_id` | The snapshot is deleted permanently. |

## Behaviour

- **Project boundary.** Manila lists only the token's project; `all_projects` is never sent. Reading or changing
  another project's share or snapshot gives `scope_denied`, also with an admin credential. Manila returns a
  snapshot's `project_id` only from microversion 2.17, which openstacksdk does not request, so a snapshot's owner
  is taken from its share. `share.create` refuses another project's snapshot or share network as a source.
- **Revoking access.** The preview refuses (`not_found`) an access rule that belongs to a different share, so it
  never shows another share's grantee; Manila's own `deny_access` refuses that rule too.
- **No access keys.** Access rules never return `access_key` (for cephx it is the secret that grants access).
  Administrator export locations are filtered out.
- **Granting access is high risk.** The preview lists the existing rules, warns when an IP rule covers every address
  (`0.0.0.0/0` or `::/0`), and notes read-write access.
- `share.extend` refuses a size that is not larger; shrinking is not offered. A share deletion preview counts that
  share's snapshots, which Manila requires to be deleted first.
- **Waiting.** `share.create` and `share.extend` accept `wait`. Other operations return `accepted`.

## Known limitations

- Not live tested; operations are unit tested against mocked responses. No share networks or security services as operations, replicas, groups, transfers, manage and
  unmanage, metadata, revert to snapshot, or quotas yet.
