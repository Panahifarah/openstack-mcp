# Instance HA (Masakari)

Status: **Unit Tested** against mocked API responses with the real openstacksdk. **Not yet tested against a live
cloud**, and not enabled in the DevStack job. See [implementation status](../implementation-status.md).

- API: Instance HA v1.
- Adapter: `src/openstack_mcp/services/instance_ha.py`; dedicated tools: `src/openstack_mcp/tools/extended.py`.
- Toolset name: `instance_ha`.

## Dedicated tools

| Tool | Risk | Backed by |
|---|---|---|
| `list_ha_notifications` | read | `instance-ha.notification` |

## Resources

Read with `list_resources` / `get_resource` (`resource` = the key below) or the dedicated tools.

| Resource | Description | Get by ID | Markers | Parent (`parent_id`) | Typical role | Filters |
|---|---|---|---|---|---|---|
| `instance-ha.host` | Hosts of one failover segment. | yes | no | `segment_id` | admin | `on_maintenance`, `reserved` |
| `instance-ha.notification` | Host, process and instance failure notifications and their recovery status. | yes | no | — | admin | `status`, `type` |
| `instance-ha.segment` | Failover segments. | yes | no | — | admin | `recovery_method`, `is_enabled` |

## Operations

Run with `execute_service_operation` (`operation` = the key below, `params` = the parameters).

| Operation | Risk | Typical role | Parameters | Consequences shown in the preview |
|---|---|---|---|---|
| `instance-ha.host.set_maintenance` | medium | admin | `segment_id`, `host_id` | Failures of this host are no longer recovered automatically. |
| `instance-ha.host.unset_maintenance` | medium | admin | `segment_id`, `host_id` | Masakari acts on this host's failures again. |

## Behaviour

- Admin only by default policy.
- **IDs are UUIDs.** Masakari's `id` field is an internal integer; results report the UUID the API uses, so the IDs
  can be passed back.
- **No markers.** openstacksdk pages Masakari lists by the integer `id`, which the API does not take as a marker, so
  listings are read without server-side markers and capped at the page limit.
- Notification payloads are not returned. The only change offered is a host's maintenance flag (medium risk).

## Known limitations

- Not live tested. No segment or host creation, deletion or updates beyond maintenance, and no notification
  creation.
