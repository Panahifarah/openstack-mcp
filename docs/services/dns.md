# DNS (Designate)

Status: **Unit Tested** (every operation) against mocked API responses with the real openstacksdk. **Not yet tested against a live
cloud**, and not enabled in the DevStack job yet. See [implementation status](../implementation-status.md).

- API: DNS v2.
- Adapter: `src/openstack_mcp/services/dns.py`; dedicated tools: `src/openstack_mcp/tools/extended.py`.
- Toolset name: `dns`.

## Dedicated tools

| Tool | Risk | Backed by |
|---|---|---|
| `list_dns_zones`, `list_dns_recordsets` | read | `dns.zone`, `dns.recordset` |

## Resources

Read with `list_resources` / `get_resource` (`resource` = the key below) or the dedicated tools.

| Resource | Description | Get by ID | Markers | Parent (`parent_id`) | Typical role | Filters |
|---|---|---|---|---|---|---|
| `dns.recordset` | Record sets of one zone. | yes | yes | `zone_id` | reader | `name`, `type`, `data`, `status` |
| `dns.zone` | DNS zones of the project. | yes | yes | — | reader | `name`, `status`, `type` |

## Operations

Run with `execute_service_operation` (`operation` = the key below, `params` = the parameters). There
are no dedicated write tools for this service, which keeps the tool listing small; `list_operations` describes each
one with its JSON Schema.

| Operation | Risk | Typical role | Parameters | Consequences shown in the preview |
|---|---|---|---|---|
| `dns.recordset.create` | medium | member | `records`, `ttl`, `description`, `zone_id`, `name`, `type` | The name starts resolving to these records once the zone is ACTIVE. |
| `dns.recordset.delete` | high | member | `zone_id`, `recordset_id` | The name stops resolving for this type as caches expire. |
| `dns.recordset.update` | high | member | `records`, `ttl`, `description`, `zone_id`, `recordset_id` | Clients follow the new records as cached answers expire (up to the old TTL). |
| `dns.zone.create` | medium | member | `name`, `email`, `ttl`, `description` | The zone is served by Designate's name servers; delegate it at the parent zone for it to resolve publicly. |
| `dns.zone.delete` | high | member | `zone_id` | Every name in the zone stops resolving. |

## Behaviour

- **Project boundary.** Designate lists only the token's project unless the `all-projects` header is sent, which this
  server never sends. Zones and record sets of another project give `scope_denied`.
- **Live DNS.** A change to an existing record set can redirect traffic, so updates and deletions are high risk. Their
  previews show the current records and TTL, and for an update the new records. Creating a record set that already
  exists shows the existing one.
- Names are fully qualified with the trailing dot. A record set name outside its zone is refused before any request:
  it must be the zone apex or a name below it, compared label by label without regard to case. Records are 1–1024
  characters without control characters, at most 100 per set.
- Reading one record set with `get_resource` needs its zone as `parent_id`.
- Designate applies changes asynchronously: results are `accepted` with the `PENDING` status.

## Known limitations

- Not live tested. No secondary zones, zone transfers, imports and exports, shares, PTR records for floating IPs,
  TLDs, pools, or quotas yet.
