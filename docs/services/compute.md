# Compute (Nova)

Status: **Unit Tested** against mocked Nova responses with the real openstacksdk. **Not yet tested against a live
Nova.** See [implementation status](../implementation-status.md).

- API: Compute v2.1. openstacksdk negotiates the microversion; 4.26.0 knows up to 2.100.
- Adapter: `src/openstack_mcp/services/compute.py`; tools: `src/openstack_mcp/tools/compute.py`.
- Toolset name: `compute`.

## Dedicated tools

| Tool | Risk | Backed by |
|---|---|---|
| `list_servers`, `get_server` | read | `compute.server` |
| `list_flavors`, `list_keypairs` | read | `compute.flavor`, `compute.keypair` |
| `get_server_console_output` | read | Nova console log. The text is written by the guest and can contain secrets that the guest logged |
| `get_server_diagnostics` | read | Nova diagnostics (usually admin) |
| `get_compute_quotas` | read | Quota set with usage, for the scoped project only |
| `get_compute_usage` | read | `os-simple-tenant-usage`, for the scoped project, default last 30 days |
| `create_server`, `attach_volume` | medium | `compute.server.create`, `compute.server.attach_volume` |
| `create_server_snapshot` | medium | `compute.server.create_image` |
| `delete_server`, `resize_server`, `rebuild_server`, `detach_volume` | high | `compute.server.delete`, `.resize`, `.rebuild`, `.detach_volume` |
| `server_action` | per action | start, stop, reboot, pause, unpause, suspend, resume, lock, unlock, shelve, shelve_offload, unshelve, unrescue, confirm_resize, revert_resize. Only actions within the policy's maximum risk appear in its `action` enum |

## Resources

Read with `list_resources` / `get_resource` (`resource` = the key below) or the dedicated tools.

| Resource | Description | Get by ID | Markers | Parent (`parent_id`) | Typical role | Filters |
|---|---|---|---|---|---|---|
| `compute.aggregate` | Host aggregates (admin). | yes | no | — | admin | — |
| `compute.availability_zone` | Compute availability zones. | no | no | — | reader | — |
| `compute.compute_service` | Nova services per host (admin). | no | no | — | admin | `binary`, `host` |
| `compute.flavor` | Instance sizes (vCPU, RAM, disk) available to the project. | yes | yes | — | reader | `min_ram`, `min_disk`, `is_public` |
| `compute.hypervisor` | Hypervisors and their capacity (admin). | yes | yes | — | admin | `hypervisor_hostname_pattern` |
| `compute.keypair` | SSH key pairs of the current user (public data only). | yes | yes | — | reader | — |
| `compute.migration` | Server migrations (admin). | no | no | — | admin | `status`, `migration_type`, `server_id` |
| `compute.server` | Virtual machine instances in the project. | yes | yes | — | reader | `name`, `status`, `flavor`, `image`, `availability_zone`, `ipv4_address`, `tags`, `changes_since`, `sort_key`, `sort_dir` |
| `compute.server_action` | Action history (instance actions) of a server. | no | no | `server_id` | reader | — |
| `compute.server_group` | Server groups (affinity and anti-affinity policies). | yes | yes | — | reader | — |
| `compute.server_interface` | Network interfaces (ports) attached to a server. | no | no | `server_id` | reader | — |
| `compute.volume_attachment` | Volumes attached to a server. | no | no | `server_id` | reader | — |

## Operations

Run with `execute_service_operation` (`operation` = the key below, `params` = the parameters) or the dedicated tools.

| Operation | Risk | Typical role | Parameters | Consequences shown in the preview |
|---|---|---|---|---|
| `compute.keypair.delete` | high | member | `name` | New servers can no longer use this key; existing servers keep their injected key. |
| `compute.keypair.import` | low | member | `name`, `public_key` | Registers an existing SSH public key. |
| `compute.server.add_security_group` | high | member | `server_id`, `security_group` | The group's rules start allowing traffic to the server immediately. |
| `compute.server.attach_volume` | medium | member | `server_id`, `volume_id`, `device` | Attaches a volume to the server. |
| `compute.server.confirm_resize` | medium | member | `wait`, `server_id` | Finalizes a resize; the old flavor allocation is released. |
| `compute.server.create` | medium | member | `wait`, `name`, `flavor_id`, `image_id`, `boot_volume_id`, `network_ids`, `port_ids`, `key_name`, `security_groups`, `availability_zone`, `server_group_id`, `metadata`, `user_data` | Creates a server that consumes compute quota and starts billing. |
| `compute.server.create_image` | medium | member | `server_id`, `name` | Creates a new image that consumes image storage quota. |
| `compute.server.delete` | high | member | `wait`, `server_id` | Permanently deletes the server and its ephemeral disks. Volumes marked delete_on_termination are deleted with it. Fixed IP addresses are released; floating IPs are disassociated, not deleted. |
| `compute.server.delete_metadata` | low | member | `server_id`, `keys` | Removes metadata keys from the server. |
| `compute.server.detach_volume` | high | member | `server_id`, `volume_id` | The guest loses the disk immediately; unflushed writes may be lost. |
| `compute.server.get_console_url` | medium | member | `server_id`, `console_type` | The URL grants interactive console access to whoever holds it. |
| `compute.server.lock` | low | member | `wait`, `server_id` | Prevents non-admin users from changing the server. |
| `compute.server.migrate` | high | admin | `wait`, `server_id`, `live`, `host`, `block_migration` | Cold migration stops the server; live migration may briefly pause it. Cold migration must then be confirmed (confirm_resize). |
| `compute.server.pause` | high | member | `wait`, `server_id` | Freezes the server in memory; it stops responding until unpaused. |
| `compute.server.reboot` | high | member | `wait`, `server_id`, `reboot_type` | Restarts the server; services on it are interrupted. |
| `compute.server.rebuild` | high | member | `wait`, `server_id`, `image_id` | All data on the root disk is replaced by the image. |
| `compute.server.remove_security_group` | high | member | `server_id`, `security_group` | Traffic allowed only by this group is blocked immediately. |
| `compute.server.rescue` | high | member | `wait`, `server_id`, `image_id` | The server is rebooted into a rescue system; normal services stop. |
| `compute.server.resize` | high | member | `wait`, `server_id`, `flavor_id` | The server is stopped and restarted, possibly on another host. The resize must then be confirmed or reverted. |
| `compute.server.resume` | low | member | `wait`, `server_id` | Resumes a suspended server. |
| `compute.server.revert_resize` | medium | member | `wait`, `server_id` | Returns a resized server to its previous flavor. |
| `compute.server.set_metadata` | low | member | `server_id`, `metadata` | Sets metadata keys on the server. |
| `compute.server.shelve` | high | member | `wait`, `server_id` | Stops the server and snapshots it; it may be offloaded from its host. |
| `compute.server.shelve_offload` | high | member | `wait`, `server_id` | Frees the host resources of a shelved server; unshelving may place it elsewhere. |
| `compute.server.start` | low | member | `wait`, `server_id` | Powers on a stopped server. |
| `compute.server.stop` | high | member | `wait`, `server_id` | Powers off the server; running workloads stop and unsaved data may be lost. |
| `compute.server.suspend` | high | member | `wait`, `server_id` | Saves the server's memory to disk and stops it; it stops responding. |
| `compute.server.unlock` | low | member | `wait`, `server_id` | Allows changes to the server again. |
| `compute.server.unpause` | low | member | `wait`, `server_id` | Resumes a paused server. |
| `compute.server.unrescue` | low | member | `wait`, `server_id` | Returns a rescued server to normal operation (reboots it). |
| `compute.server.unshelve` | low | member | `wait`, `server_id` | Restores a shelved server. |
| `compute.server_group.create` | low | member | `name`, `policy` | Creates a server group with a placement policy. |
| `compute.server_group.delete` | high | member | `server_group_id` | Member servers keep running but lose the group's placement policy. |

## Behaviour

- **Project boundary.** Listings use Nova's default project scope; `all_projects` is never sent. Reading or changing
  a server by ID first checks that its `project_id` is the call's project. A server in another project gives
  `scope_denied`, even when the credential's role could reach it.
- **Fields never returned.** The admin password (`adminPass`), `user_data`, and key pair private keys are not in any
  output model. Rescue never sets or returns an admin password. Key pairs can only be imported from a public key;
  input containing `PRIVATE KEY` is refused.
- **Previews** for high-risk server operations list the target, its status, attached volumes (and whether each is
  deleted with the server), addresses, and whether the server is locked.
- **Asynchronous actions** return `status: accepted` and `final: false` unless the final state was observed.
  With `wait: true` the server polls every 2 seconds, up to the smaller of `wait_timeout_seconds` and
  `call_timeout_seconds` − 5 seconds. A timeout adds a warning; `ERROR` gives a `conflict` error carrying Nova's
  fault message. Lock and unlock are reported final as soon as the change is visible.
- **Resources from elsewhere.** `create_server` refuses a boot volume, port, server group or security group of
  another project, and a private network of another project (shared and external networks are allowed), before it
  sends anything to Nova. `attach_volume` refuses another project's volume, and `add_security_group` another
  project's group. A security group given by name is looked up in the call's project and must match exactly one
  group. These checks matter for administrator credentials, which Nova would otherwise let reach other projects.
  They are unit tested only.
- **IDs for server writes.** Server operations take the server UUID, never a name, so an ambiguous name cannot
  pick the wrong server.
- **Pagination.** Servers, flavors, key pairs, hypervisors and server groups support markers. The other listings
  are bounded by `limit` and report `complete: false` when truncated.

## Known limitations

- Not live tested. Microversion-dependent fields (for example `pinned_availability_zone`) depend on what the cloud
  and openstacksdk negotiate.
- `add_security_group` / `remove_security_group` pass the given name or ID to Nova's server action unchanged, after
  the ownership check above for `add_security_group`.
- `create_server_snapshot` and `attach_volume` return as soon as Nova accepts them; they do not wait.
- Floating IPs, ports and networks are in the [Network adapter](network.md).
- No evacuate, force-delete, restore, reset-state, host or aggregate changes yet.
