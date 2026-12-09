# Reservation (Blazar)

Status: **Unit Tested** against mocked API responses with the real openstacksdk session. **Not yet tested against
a live cloud**, and not enabled in the DevStack job. See [implementation status](../implementation-status.md).

openstacksdk has no typed resources for this service, so the adapter uses **declared REST calls**: fixed paths in
code, typed values encoded into them, and an explicit major API version. See
[declared REST calls](README.md#declared-rest-calls).

- API: Blazar v1, microversion `reservation 1.0`.
- Adapter: `src/openstack_mcp/services/reservation.py`. No dedicated tools; use the generic tools.
- Toolset name: `reservation`.

## Resources

Read with `list_resources` / `get_resource` (`resource` = the key below).

| Resource | Description | Get by ID | Markers | Parent (`parent_id`) | Typical role | Filters |
|---|---|---|---|---|---|---|
| `reservation.host` | Compute hosts enrolled in Blazar for reservation. | yes | no | — | admin | — |
| `reservation.lease` | Leases of the project with their reservations. | yes | no | — | reader | — |

## Operations

Run with `execute_service_operation` (`operation` = the key below, `params` = the parameters).

| Operation | Risk | Typical role | Parameters | Consequences shown in the preview |
|---|---|---|---|---|
| `reservation.lease.delete` | high | member | `lease_id` | Reserved capacity is released; instances on reserved hosts may be deleted. |

## Behaviour

- **Project filtering is local.** Blazar shows an admin every project's leases and documents no filters, so the
  adapter drops other projects' leases after reading them.
- Trust IDs, lease events and host CPU details are not returned. Reservations are summarised (ID, type, status).
- Deleting a lease is high risk; the preview warns when the lease is active.

## Known limitations

- Not live tested. No lease creation or update; hosts are read-only.
