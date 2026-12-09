# Placement

Status: **Unit Tested** against mocked API responses with the real openstacksdk. **Not yet tested against a live
cloud.** See [implementation status](../implementation-status.md).

- API: Placement v1. openstacksdk negotiates the microversion; 4.26.0 knows up to 1.38.
- Adapter: `src/openstack_mcp/services/placement.py`; dedicated tools: `src/openstack_mcp/tools/services.py`.
- Toolset name: `placement`.

## Dedicated tools

| Tool | Risk | Backed by |
|---|---|---|
| `list_resource_providers` | read | `placement.resource_provider` |

## Resources

Read with `list_resources` / `get_resource` (`resource` = the key below) or the dedicated tools.

| Resource | Description | Get by ID | Markers | Parent (`parent_id`) | Typical role | Filters |
|---|---|---|---|---|---|---|
| `placement.inventory` | Inventory of a resource provider. | no | no | `resource_provider_id` | admin | — |
| `placement.resource_class` | Resource classes (VCPU, MEMORY_MB, custom). | no | no | — | admin | — |
| `placement.resource_provider` | Resource providers (compute nodes, pools). | yes | no | — | admin | `name`, `in_tree`, `member_of`, `required`, `resources` |
| `placement.trait` | Traits (capabilities) known to Placement. | no | no | — | admin | `name`, `associated` |
| `placement.usage` | Current usage of a resource provider per resource class. | no | no | `resource_provider_id` | admin | — |

## Behaviour

- Read-only by design: changing inventories, allocations or traits can break scheduling for the whole cloud.
  Placement's default policy allows only admins.

## Known limitations

- Not live tested. Allocation candidates, allocations per consumer and project usages are not implemented.
