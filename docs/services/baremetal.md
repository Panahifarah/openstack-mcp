# Bare Metal (Ironic)

Status: **Unit Tested** against mocked API responses with the real openstacksdk. **Not yet tested against a live
cloud**, and not enabled in the DevStack job yet. See [implementation status](../implementation-status.md).

- API: Bare Metal v1. openstacksdk negotiates the microversion.
- Adapter: `src/openstack_mcp/services/baremetal.py`; dedicated tools: `src/openstack_mcp/tools/extended.py`.
- Toolset name: `baremetal`.

## Dedicated tools

| Tool | Risk | Backed by |
|---|---|---|
| `list_baremetal_nodes`, `get_baremetal_node` | read | `baremetal.node` |

## Resources

Read with `list_resources` / `get_resource` (`resource` = the key below) or the dedicated tools.

| Resource | Description | Get by ID | Markers | Parent (`parent_id`) | Typical role | Filters |
|---|---|---|---|---|---|---|
| `baremetal.node` | Bare metal nodes: power, provision and maintenance state. No credentials or instance data. | yes | yes | — | admin | `provision_state`, `is_maintenance`, `associated`, `resource_class`, `conductor_group`, `fault` |
| `baremetal.port` | Bare metal ports (NIC MAC addresses) of nodes. | yes | yes | — | admin | `node_id`, `address` |

## Operations

Run with `execute_service_operation` (`operation` = the key below, `params` = the parameters). There
are no dedicated write tools for this service, which keeps the tool listing small; `list_operations` describes each
one with its JSON Schema.

| Operation | Risk | Typical role | Parameters | Consequences shown in the preview |
|---|---|---|---|---|
| `baremetal.node.set_maintenance` | medium | admin | `node_id`, `reason` | No new instances are scheduled on the node; power sync stops. |
| `baremetal.node.set_power_state` | high | admin | `node_id`, `target`, `wait` | Powering off or rebooting interrupts the workload on the node; a hard power off can lose unwritten data. |
| `baremetal.node.unset_maintenance` | medium | admin | `node_id` | The node becomes schedulable again if it is available. |

## Behaviour

- **Only safe fields are requested.** Every node and port read sends Ironic a `fields` allowlist, so `driver_info`
  (BMC credentials), `instance_info` (config drives, image details), `driver_internal_info`, `extra` and
  `properties` never reach this server. This includes the node read after a maintenance change: openstacksdk's
  `set_node_maintenance` and `unset_node_maintenance` re-read the whole node, so they are not used.
- **No provisioning actions.** `provide` can start automated cleaning, which erases disks, and `deleted` tears down
  the instance; neither is offered, nor are deploy, rescue, inspection, BIOS, RAID or firmware steps.
- **Power changes are high risk.** The preview starts with a warning when an instance runs on the node. With `wait`,
  the operation polls until Ironic reports the requested state; an Ironic `last_error` is reported as `conflict`.
- Maintenance on and off are medium risk; they run without a preview and return the node's state after the change.
- Ironic's default policy allows admins, and project owners or lessees for their own nodes.

## Known limitations

- Not live tested; operations are unit tested against mocked responses. No node creation, enrolment, updates, port groups, allocations, chassis, VIF management, console
  or boot-device control yet.
