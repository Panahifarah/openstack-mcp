# Rating (CloudKitty)

Status: **Unit Tested** against mocked API responses with the real openstacksdk session. **Not yet tested against
a live cloud**, and not enabled in the DevStack job. See [implementation status](../implementation-status.md).

openstacksdk has no typed resources for this service, so the adapter uses **declared REST calls**: fixed paths in
code, typed values encoded into them, and an explicit major API version. See
[declared REST calls](README.md#declared-rest-calls).

- API: CloudKitty v2 for the summary, v1 for rating modules.
- Adapter: `src/openstack_mcp/services/rating.py`. No dedicated tools; use the generic tools.
- Toolset name: `rating`.

## Resources

Read with `list_resources` / `get_resource` (`resource` = the key below).

| Resource | Description | Get by ID | Markers | Parent (`parent_id`) | Typical role | Filters |
|---|---|---|---|---|---|---|
| `rating.module` | Rating modules (hashmap, pyscripts, noop) and whether they are enabled. | yes | no | — | admin | — |
| `rating.summary` | Rated usage of the project for a period: quantity and cost, optionally per type or resource. | no | no | — | reader | `begin`, `end`, `groupby` |

## Operations

None: this adapter is read-only.

## Behaviour

- **The summary is always filtered to the call's project** (`filters=project_id:<id>`), also for admins.
- One request reads up to 1,000 summary rows (CloudKitty pages by offset, which this adapter does not follow); the
  page limit applies on top.
- Rating modules are admin only by default policy. `hot-config` is reported as `hot_config`.

## Known limitations

- Not live tested. No dataframes, no rating rules (hashmap mappings, pyscripts), no module changes.
