"""Cinder (block storage) adapter. Listings use Cinder's default project scope."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Literal

from pydantic import Field, model_validator

from openstack_mcp.core.errors import ErrorCategory, ToolError
from openstack_mcp.security.policy import Risk
from openstack_mcp.services.base import (
    REGISTRY,
    ActionResult,
    Args,
    OperationDescriptor,
    ResourceDescriptor,
    SdkModel,
    Uuid,
    count_upto,
    done,
    ensure_owned,
    owned_target,
    poll,
    poll_gone,
    wait_seconds,
)

if TYPE_CHECKING:
    from openstack_mcp.core.execution import ExecutionContext

SERVICE = "block-storage"


class Volume(SdkModel):
    id: str
    name: str | None = None
    status: str | None = None
    size: int | None = Field(default=None, description="GiB.")
    volume_type: str | None = None
    availability_zone: str | None = None
    is_bootable: bool | None = None
    is_encrypted: bool | None = None
    is_multiattach: bool | None = None
    attachments: list[dict[str, Any]] | None = None
    snapshot_id: str | None = None
    source_volume_id: str | None = None
    image_id: str | None = None
    metadata: dict[str, str] | None = None
    description: str | None = None
    project_id: str | None = None
    created_at: str | None = None
    updated_at: str | None = None


class Snapshot(SdkModel):
    id: str
    name: str | None = None
    status: str | None = None
    volume_id: str | None = None
    size: int | None = None
    progress: str | None = None
    description: str | None = None
    project_id: str | None = None
    created_at: str | None = None


class Backup(SdkModel):
    id: str
    name: str | None = None
    status: str | None = None
    volume_id: str | None = None
    snapshot_id: str | None = None
    size: int | None = None
    is_incremental: bool | None = None
    has_dependent_backups: bool | None = None
    availability_zone: str | None = None
    fail_reason: str | None = None
    description: str | None = None
    project_id: str | None = None
    created_at: str | None = None


class VolumeType(SdkModel):
    id: str
    name: str | None = None
    description: str | None = None
    is_public: bool | None = None


VolumeStatus = Literal[
    "creating",
    "available",
    "reserved",
    "attaching",
    "detaching",
    "in-use",
    "maintenance",
    "deleting",
    "awaiting-transfer",
    "error",
    "error_deleting",
    "backing-up",
    "restoring-backup",
    "error_backing-up",
    "error_restoring",
    "error_extending",
    "downloading",
    "uploading",
    "retyping",
    "extending",
]


class VolumeFilters(Args):
    name: str | None = Field(default=None, max_length=255)
    status: VolumeStatus | None = None


class SnapshotFilters(Args):
    name: str | None = Field(default=None, max_length=255)
    status: str | None = Field(default=None, max_length=32)
    volume_id: Uuid | None = None


REGISTRY.resource(
    ResourceDescriptor(
        SERVICE,
        "volume",
        "Volumes of the project.",
        Volume,
        list_fn=lambda ctx, q, p: ctx.conn.block_storage.volumes(details=True, **q),
        get_fn=lambda ctx, i, p: ctx.conn.block_storage.get_volume(i),
        filters=VolumeFilters,
        marker_supported=True,
        owner_attr="project_id",
    )
)
REGISTRY.resource(
    ResourceDescriptor(
        SERVICE,
        "snapshot",
        "Volume snapshots of the project.",
        Snapshot,
        list_fn=lambda ctx, q, p: ctx.conn.block_storage.snapshots(details=True, **q),
        get_fn=lambda ctx, i, p: ctx.conn.block_storage.get_snapshot(i),
        filters=SnapshotFilters,
        marker_supported=True,
        owner_attr="project_id",
    )
)
REGISTRY.resource(
    ResourceDescriptor(
        SERVICE,
        "backup",
        "Volume backups of the project.",
        Backup,
        list_fn=lambda ctx, q, p: ctx.conn.block_storage.backups(details=True, **q),
        get_fn=lambda ctx, i, p: ctx.conn.block_storage.get_backup(i),
        filters=SnapshotFilters,
        marker_supported=True,
        owner_attr="project_id",
    )
)
REGISTRY.resource(
    ResourceDescriptor(
        SERVICE,
        "volume_type",
        "Volume types available to the project.",
        VolumeType,
        list_fn=lambda ctx, q, p: ctx.conn.block_storage.types(**q),
        get_fn=lambda ctx, i, p: ctx.conn.block_storage.get_type(i),
    )
)

# --------------------------------------------------------------------------- operations


def _wait_volume(
    ctx: ExecutionContext, op: str, volume_id: str, wait: bool, targets: tuple[str, ...]
) -> ActionResult:
    vol = ctx.conn.block_storage.get_volume(volume_id)
    final = vol.status in targets
    if wait and not final:
        vol, final = poll(
            lambda: ctx.conn.block_storage.get_volume(volume_id),
            lambda v: v.status in targets,
            lambda v: str(v.status).startswith("error"),
            wait_seconds(ctx),
        )
        if str(vol.status).startswith("error"):
            raise ToolError(
                ErrorCategory.CONFLICT,
                f"The volume went to {vol.status}.",
                details={"volume_id": volume_id},
            )
        if not final:
            ctx.warn("Timed out waiting; the operation may still finish.")
    if not final:
        ctx.accepted()
    return ActionResult(
        operation=op,
        resource_type="block-storage.volume",
        resource_id=vol.id,
        resource_name=vol.name,
        state=vol.status,
        final=final,
    )


class WaitArgs(Args):
    wait: bool = Field(default=False, description="Poll until the final state (bounded).")


class CreateVolumeArgs(WaitArgs):
    size: int = Field(ge=1, le=65536, description="GiB.")
    name: str | None = Field(default=None, max_length=255)
    description: str | None = Field(default=None, max_length=255)
    volume_type: str | None = Field(default=None, max_length=255)
    availability_zone: str | None = Field(default=None, max_length=255)
    image_id: Uuid | None = Field(default=None, description="Create a bootable volume.")
    snapshot_id: Uuid | None = None
    source_volume_id: Uuid | None = None
    metadata: dict[str, str] = Field(default_factory=dict, max_length=64)

    @model_validator(mode="after")
    def _one_source(self) -> CreateVolumeArgs:
        sources = [self.image_id, self.snapshot_id, self.source_volume_id]
        if sum(s is not None for s in sources) > 1:
            raise ValueError("give at most one of image_id, snapshot_id, source_volume_id")
        return self


def _create_volume(ctx: ExecutionContext, p: CreateVolumeArgs) -> ActionResult:
    if p.snapshot_id:
        ensure_owned(
            ctx, ctx.conn.block_storage.get_snapshot(p.snapshot_id), "project_id", "snapshot"
        )
    if p.source_volume_id:
        ensure_owned(
            ctx, ctx.conn.block_storage.get_volume(p.source_volume_id), "project_id", "volume"
        )
    attrs = p.model_dump(exclude_none=True, exclude={"wait"})
    if not attrs.get("metadata"):
        attrs.pop("metadata", None)
    vol = ctx.conn.block_storage.create_volume(**attrs)
    ctx.targets.append(vol.id)
    return _wait_volume(ctx, "block-storage.volume.create", vol.id, p.wait, ("available",))


class VolumeRef(Args):
    volume_id: Uuid


_vol_target = owned_target("volume", lambda c, i: c.conn.block_storage.get_volume(i), "volume_id")


def _vol_deps(ctx: ExecutionContext, p: Any) -> list[str]:
    vol = ctx.conn.block_storage.get_volume(p.volume_id)
    deps = [f"status {vol.status}, {vol.size} GiB"]
    for att in vol.attachments or []:
        deps.append(f"attached to server {att.get('server_id')} as {att.get('device')}")
    snaps = count_upto(ctx.conn.block_storage.snapshots(volume_id=p.volume_id))
    if snaps != "0":
        deps.append(f"{snaps} snapshot(s) depend on it")
    if vol.is_bootable:
        deps.append("the volume is bootable")
    return deps


class UpdateVolumeArgs(VolumeRef):
    name: str | None = Field(default=None, max_length=255)
    description: str | None = Field(default=None, max_length=255)


def _update_volume(ctx: ExecutionContext, p: UpdateVolumeArgs) -> ActionResult:
    attrs = p.model_dump(exclude_none=True, exclude={"volume_id"})
    if not attrs:
        raise ToolError(ErrorCategory.INVALID_ARGUMENT, "Nothing to update.")
    vol = ctx.conn.block_storage.update_volume(p.volume_id, **attrs)
    return done("block-storage.volume.update", "block-storage.volume", vol)


class ExtendArgs(VolumeRef, WaitArgs):
    new_size: int = Field(ge=1, le=65536, description="New size in GiB; must be larger.")


def _extend(ctx: ExecutionContext, p: ExtendArgs) -> ActionResult:
    vol = ctx.conn.block_storage.get_volume(p.volume_id)
    if p.new_size <= (vol.size or 0):
        raise ToolError(ErrorCategory.INVALID_ARGUMENT, f"new_size must exceed {vol.size} GiB.")
    ctx.conn.block_storage.extend_volume(p.volume_id, p.new_size)
    return _wait_volume(
        ctx, "block-storage.volume.extend", p.volume_id, p.wait, ("available", "in-use")
    )


class RetypeArgs(VolumeRef):
    new_type: str = Field(min_length=1, max_length=255)
    migration_policy: Literal["never", "on-demand"] = "never"


def _retype(ctx: ExecutionContext, p: RetypeArgs) -> ActionResult:
    ctx.conn.block_storage.retype_volume(p.volume_id, p.new_type, p.migration_policy)
    ctx.accepted()
    return ActionResult(
        operation="block-storage.volume.retype",
        resource_type="block-storage.volume",
        resource_id=p.volume_id,
        final=False,
        detail={"new_type": p.new_type},
    )


class DeleteVolumeArgs(VolumeRef, WaitArgs):
    pass


def _delete_volume(ctx: ExecutionContext, p: DeleteVolumeArgs) -> ActionResult:
    ctx.conn.block_storage.delete_volume(p.volume_id, ignore_missing=False)
    final = False
    if p.wait:
        final = poll_gone(lambda: ctx.conn.block_storage.get_volume(p.volume_id), wait_seconds(ctx))
        if not final:
            ctx.warn("Deletion was requested but not confirmed within the wait timeout.")
    if not final:
        ctx.accepted()
    return ActionResult(
        operation="block-storage.volume.delete",
        resource_type="block-storage.volume",
        resource_id=p.volume_id,
        state="deleted" if final else "deleting",
        final=final,
    )


REGISTRY.operation(
    OperationDescriptor(
        SERVICE,
        "volume",
        "create",
        "Create volume",
        "Creates an empty volume, or one from an image, snapshot or volume.",
        Risk.MEDIUM,
        CreateVolumeArgs,
        _create_volume,
        consequences=("Creates a volume that consumes storage quota.",),
    )
)
REGISTRY.operation(
    OperationDescriptor(
        SERVICE,
        "volume",
        "update",
        "Update volume",
        "Changes name or description.",
        Risk.LOW,
        UpdateVolumeArgs,
        _update_volume,
        target=_vol_target,
        idempotent=True,
    )
)
REGISTRY.operation(
    OperationDescriptor(
        SERVICE,
        "volume",
        "extend",
        "Extend volume",
        "Grows a volume.",
        Risk.MEDIUM,
        ExtendArgs,
        _extend,
        target=_vol_target,
        consequences=("Volumes cannot shrink again. The guest must grow its file system itself.",),
    )
)
REGISTRY.operation(
    OperationDescriptor(
        SERVICE,
        "volume",
        "retype",
        "Retype volume",
        "Changes the volume type.",
        Risk.HIGH,
        RetypeArgs,
        _retype,
        target=_vol_target,
        dependencies=_vol_deps,
        consequences=(
            "With migration_policy on-demand, the data may be moved to another "
            "backend, which can take long and affect attached servers.",
        ),
    )
)
REGISTRY.operation(
    OperationDescriptor(
        SERVICE,
        "volume",
        "delete",
        "Delete volume",
        "Deletes a volume.",
        Risk.HIGH,
        DeleteVolumeArgs,
        _delete_volume,
        target=_vol_target,
        dependencies=_vol_deps,
        consequences=(
            "The volume and its data are deleted permanently.",
            "Cinder refuses while it is attached or has snapshots.",
        ),
    )
)


class CreateSnapshotArgs(VolumeRef):
    name: str | None = Field(default=None, max_length=255)
    description: str | None = Field(default=None, max_length=255)
    force: bool = Field(
        default=False, description="Allow snapshotting an attached volume (may be inconsistent)."
    )


def _create_snapshot(ctx: ExecutionContext, p: CreateSnapshotArgs) -> ActionResult:
    snap = ctx.conn.block_storage.create_snapshot(**p.model_dump(exclude_none=True))
    ctx.targets.append(snap.id)
    ctx.accepted()
    return ActionResult(
        operation="block-storage.snapshot.create",
        resource_type="block-storage.snapshot",
        resource_id=snap.id,
        resource_name=snap.name,
        state=snap.status,
        final=False,
    )


class SnapshotRef(Args):
    snapshot_id: Uuid


def _delete_snapshot(ctx: ExecutionContext, p: SnapshotRef) -> ActionResult:
    ctx.conn.block_storage.delete_snapshot(p.snapshot_id, ignore_missing=False)
    ctx.accepted()
    return ActionResult(
        operation="block-storage.snapshot.delete",
        resource_type="block-storage.snapshot",
        resource_id=p.snapshot_id,
        state="deleting",
        final=False,
    )


class CreateBackupArgs(VolumeRef):
    name: str | None = Field(default=None, max_length=255)
    description: str | None = Field(default=None, max_length=255)
    is_incremental: bool = False
    force: bool = Field(default=False, description="Allow backing up an attached volume.")


def _create_backup(ctx: ExecutionContext, p: CreateBackupArgs) -> ActionResult:
    backup = ctx.conn.block_storage.create_backup(**p.model_dump(exclude_none=True))
    ctx.targets.append(backup.id)
    ctx.accepted()
    return ActionResult(
        operation="block-storage.backup.create",
        resource_type="block-storage.backup",
        resource_id=backup.id,
        resource_name=backup.name,
        state=backup.status,
        final=False,
    )


class BackupRef(Args):
    backup_id: Uuid


class RestoreArgs(BackupRef):
    volume_id: Uuid | None = Field(
        default=None, description="Overwrite this existing volume. Omit to create a new one."
    )
    name: str | None = Field(default=None, max_length=255, description="Name of a new volume.")


_backup_target = owned_target(
    "backup", lambda c, i: c.conn.block_storage.get_backup(i), "backup_id"
)


def _restore_deps(ctx: ExecutionContext, p: RestoreArgs) -> list[str]:
    if p.volume_id is None:
        return ["restores into a new volume"]
    vol = ctx.conn.block_storage.get_volume(p.volume_id)
    ensure_owned(ctx, vol, "project_id", "volume")
    return [f"ALL DATA on volume {vol.id} ({vol.name}, {vol.size} GiB) is overwritten"]


def _restore(ctx: ExecutionContext, p: RestoreArgs) -> ActionResult:
    if p.volume_id:
        ensure_owned(ctx, ctx.conn.block_storage.get_volume(p.volume_id), "project_id", "volume")
    result = ctx.conn.block_storage.restore_backup(p.backup_id, volume=p.volume_id, name=p.name)
    ctx.accepted()
    volume_id = getattr(result, "volume_id", None) or p.volume_id
    return ActionResult(
        operation="block-storage.backup.restore",
        resource_type="block-storage.volume",
        resource_id=volume_id,
        final=False,
        detail={"backup_id": p.backup_id},
    )


def _backup_deps(ctx: ExecutionContext, p: BackupRef) -> list[str]:
    backup = ctx.conn.block_storage.get_backup(p.backup_id)
    deps = [f"status {backup.status}, {backup.size} GiB, volume {backup.volume_id}"]
    if backup.has_dependent_backups:
        deps.append("incremental backups depend on it: Cinder refuses the deletion")
    return deps


def _delete_backup(ctx: ExecutionContext, p: BackupRef) -> ActionResult:
    ctx.conn.block_storage.delete_backup(p.backup_id, ignore_missing=False)
    ctx.accepted()
    return ActionResult(
        operation="block-storage.backup.delete",
        resource_type="block-storage.backup",
        resource_id=p.backup_id,
        state="deleting",
        final=False,
    )


REGISTRY.operation(
    OperationDescriptor(
        SERVICE,
        "snapshot",
        "create",
        "Create snapshot",
        "Snapshots a volume.",
        Risk.MEDIUM,
        CreateSnapshotArgs,
        _create_snapshot,
        target=_vol_target,
        consequences=("Creates a snapshot that consumes snapshot quota.",),
    )
)
REGISTRY.operation(
    OperationDescriptor(
        SERVICE,
        "snapshot",
        "delete",
        "Delete snapshot",
        "Deletes a volume snapshot.",
        Risk.HIGH,
        SnapshotRef,
        _delete_snapshot,
        target=owned_target(
            "snapshot", lambda c, i: c.conn.block_storage.get_snapshot(i), "snapshot_id"
        ),
        consequences=("The snapshot is deleted permanently; volumes created from it are kept.",),
    )
)
REGISTRY.operation(
    OperationDescriptor(
        SERVICE,
        "backup",
        "create",
        "Create backup",
        "Backs up a volume.",
        Risk.MEDIUM,
        CreateBackupArgs,
        _create_backup,
        target=_vol_target,
        consequences=("Creates a backup that consumes backup quota.",),
    )
)
REGISTRY.operation(
    OperationDescriptor(
        SERVICE,
        "backup",
        "restore",
        "Restore backup",
        "Restores a backup into a new or an existing volume.",
        Risk.HIGH,
        RestoreArgs,
        _restore,
        target=_backup_target,
        dependencies=_restore_deps,
        consequences=("Restoring into an existing volume overwrites all of its data.",),
    )
)
REGISTRY.operation(
    OperationDescriptor(
        SERVICE,
        "backup",
        "delete",
        "Delete backup",
        "Deletes a volume backup.",
        Risk.HIGH,
        BackupRef,
        _delete_backup,
        target=_backup_target,
        dependencies=_backup_deps,
        consequences=("The backup is deleted permanently.",),
    )
)


def volume_quota(ctx: ExecutionContext, project_id: str) -> tuple[dict[str, Any], dict[str, Any]]:
    qs = ctx.conn.block_storage.get_quota_set(project_id, usage=True)
    raw = qs.to_dict(computed=False)
    keys = (
        "volumes",
        "gigabytes",
        "snapshots",
        "backups",
        "backup_gigabytes",
        "per_volume_gigabytes",
    )
    usage = raw.get("usage") if isinstance(raw.get("usage"), dict) else {}
    limits = {k: raw.get(k) for k in keys if raw.get(k) is not None}
    return limits, {k: v for k, v in (usage or {}).items() if k in keys}
