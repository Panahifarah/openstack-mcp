# Block Storage (Cinder)

Status: **Unit Tested** against mocked API responses with the real openstacksdk. **Not yet tested against a live
cloud.** See [implementation status](../implementation-status.md).

- API: Block Storage v3. openstacksdk negotiates the microversion; 4.26.0 knows up to 3.65.
- Adapter: `src/openstack_mcp/services/block_storage.py`; dedicated tools: `src/openstack_mcp/tools/services.py`.
- Toolset name: `block_storage`.

## Dedicated tools

| Tool | Risk | Backed by |
|---|---|---|
| `list_volumes`, `get_volume`, `list_volume_snapshots`, `list_volume_types` | read | the resources below |
| `create_volume`, `extend_volume`, `create_volume_snapshot` | medium | `block-storage.volume.create`, `.extend`, `block-storage.snapshot.create` |
| `delete_volume` | high | `block-storage.volume.delete` |
| `attach_volume` (medium), `detach_volume` (high) | | Nova operations `compute.server.attach_volume`, `.detach_volume` (toolset `compute`) |

## Resources

Read with `list_resources` / `get_resource` (`resource` = the key below) or the dedicated tools.

| Resource | Description | Get by ID | Markers | Parent (`parent_id`) | Typical role | Filters |
|---|---|---|---|---|---|---|
| `block-storage.backup` | Volume backups of the project. | yes | yes | — | reader | `name`, `status`, `volume_id` |
| `block-storage.snapshot` | Volume snapshots of the project. | yes | yes | — | reader | `name`, `status`, `volume_id` |
| `block-storage.volume` | Volumes of the project. | yes | yes | — | reader | `name`, `status` |
| `block-storage.volume_type` | Volume types available to the project. | yes | no | — | reader | — |

## Operations

Run with `execute_service_operation` (`operation` = the key below, `params` = the parameters) or the dedicated tools.

| Operation | Risk | Typical role | Parameters | Consequences shown in the preview |
|---|---|---|---|---|
| `block-storage.backup.create` | medium | member | `volume_id`, `name`, `description`, `is_incremental`, `force` | Creates a backup that consumes backup quota. |
| `block-storage.backup.delete` | high | member | `backup_id` | The backup is deleted permanently. |
| `block-storage.backup.restore` | high | member | `backup_id`, `volume_id`, `name` | Restoring into an existing volume overwrites all of its data. |
| `block-storage.snapshot.create` | medium | member | `volume_id`, `name`, `description`, `force` | Creates a snapshot that consumes snapshot quota. |
| `block-storage.snapshot.delete` | high | member | `snapshot_id` | The snapshot is deleted permanently; volumes created from it are kept. |
| `block-storage.volume.create` | medium | member | `wait`, `size`, `name`, `description`, `volume_type`, `availability_zone`, `image_id`, `snapshot_id`, `source_volume_id`, `metadata` | Creates a volume that consumes storage quota. |
| `block-storage.volume.delete` | high | member | `wait`, `volume_id` | The volume and its data are deleted permanently. Cinder refuses while it is attached or has snapshots. |
| `block-storage.volume.extend` | medium | member | `wait`, `volume_id`, `new_size` | Volumes cannot shrink again. The guest must grow its file system itself. |
| `block-storage.volume.retype` | high | member | `volume_id`, `new_type`, `migration_policy` | With migration_policy on-demand, the data may be moved to another backend, which can take long and affect attached servers. |
| `block-storage.volume.update` | low | member | `volume_id`, `name`, `description` | Changes name or description. |

## Behaviour

- **Project boundary.** Listings use Cinder's default project scope; `all_projects` is never sent. Cinder only
  returns a volume's owning project to admins. Where it does, reading or changing another project's volume gives
  `scope_denied`.
- **Previews** list attachments, dependent snapshots (up to `50+`) and whether the volume is bootable. Restoring a
  backup into an existing volume states that all its data is overwritten.
- **Waiting.** `create_volume`, `extend_volume` and `delete_volume` accept `wait`. Snapshot, backup, retype and
  restore return `accepted`.
- `extend_volume` refuses a size that is not larger. `create_volume` accepts at most one source.

## Known limitations

- Not live tested. No volume transfer, groups, QoS specs, manage and unmanage, or attachment API (attach through
  Nova).
