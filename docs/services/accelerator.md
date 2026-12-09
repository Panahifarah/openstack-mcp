# Accelerator (Cyborg)

Status: **Unit Tested** against mocked API responses with the real openstacksdk. **Not yet tested against a live
cloud**, and not enabled in the DevStack job. See [implementation status](../implementation-status.md).

- API: Accelerator v2.
- Adapter: `src/openstack_mcp/services/accelerator.py`. No dedicated tools; use the generic tools.
- Toolset name: `accelerator`.

## Resources

Read with `list_resources` / `get_resource` (`resource` = the key below) or the dedicated tools.

| Resource | Description | Get by ID | Markers | Parent (`parent_id`) | Typical role | Filters |
|---|---|---|---|---|---|---|
| `accelerator.accelerator_request` | Accelerator requests (ARQs) bound to instances. | yes | no | — | reader | — |
| `accelerator.deployable` | Deployables (programmable parts of devices). | yes | no | — | admin | — |
| `accelerator.device` | Accelerator devices (GPU, FPGA, ...) found on hosts. | yes | no | — | admin | — |
| `accelerator.device_profile` | Device profiles that flavors request. | yes | no | — | reader | — |

## Operations

None: this adapter is read-only.

## Behaviour

- Read-only. Devices and deployables are typically admin-only.

## Known limitations

- Not live tested. No device profile or accelerator request management, and no device enable or disable.
