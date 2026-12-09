# Alarm (Aodh)

Status: **Unit Tested** against mocked API responses with the real openstacksdk session. **Not yet tested against
a live cloud**, and not enabled in the DevStack job. See [implementation status](../implementation-status.md).

openstacksdk has no typed resources for this service, so the adapter uses **declared REST calls**: fixed paths in
code, typed values encoded into them, and an explicit major API version. See
[declared REST calls](README.md#declared-rest-calls).

- API: Aodh v2.
- Adapter: `src/openstack_mcp/services/alarm.py`. No dedicated tools; use the generic tools.
- Toolset name: `alarm`.

## Resources

Read with `list_resources` / `get_resource` (`resource` = the key below).

| Resource | Description | Get by ID | Markers | Parent (`parent_id`) | Typical role | Filters |
|---|---|---|---|---|---|---|
| `alarm.alarm` | Telemetry alarms of the project (no actions or rules). | yes | yes | — | reader | `name`, `type`, `state`, `severity`, `enabled` |
| `alarm.alarm_history` | State and rule changes of one alarm (no change details). | no | no | `alarm_id` | reader | — |

## Operations

Run with `execute_service_operation` (`operation` = the key below, `params` = the parameters).

| Operation | Risk | Typical role | Parameters | Consequences shown in the preview |
|---|---|---|---|---|
| `alarm.alarm.delete` | high | member | `alarm_id` | Actions the alarm triggers, such as Heat autoscaling or notifications, stop. Its history is no longer reachable. |

## Behaviour

- **No webhook URLs.** Alarm actions (`alarm_actions`, `ok_actions`, `insufficient_data_actions`) are URLs that can
  embed credentials, so they are not returned; nor are alarm rules, or the `detail` of history entries, which repeats
  the alarm with its actions.
- **Project pinning.** Listings always send `project_id` of the call's scope as a query clause. Aodh's query syntax
  allows only equality, one clause per field.
- History is read only after the alarm is checked to belong to the call's project.
- Paging uses Aodh's `limit` and `marker` (the alarm ID).
- Deleting an alarm is high risk: whatever it drives (Heat autoscaling, notifications) stops.

## Known limitations

- Not live tested. No alarm creation or update, no state setting, no cross-project listing.
