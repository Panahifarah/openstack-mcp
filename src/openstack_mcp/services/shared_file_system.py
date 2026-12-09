"""Manila (shared file systems) adapter.

Manila lists only the token's project unless ``all_projects`` is sent, which this server never
does. Access rule keys (``access_key``, for example cephx secrets) are never returned. Granting
access to a share exposes its data, so creating access rules is high risk.
"""

from __future__ import annotations

import ipaddress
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
    ensure_owned,
    owned_target,
    poll,
    wait_seconds,
)

if TYPE_CHECKING:
    from openstack.shared_file_system.v2._proxy import Proxy as ManilaProxy

    from openstack_mcp.core.execution import ExecutionContext

SERVICE = "shared-file-system"
KIND = "shared-file-system"


def _manila(ctx: ExecutionContext) -> ManilaProxy:
    return ctx.conn.shared_file_system


class Share(SdkModel):
    id: str
    name: str | None = None
    description: str | None = None
    status: str | None = None
    size: int | None = Field(default=None, description="GiB.")
    share_protocol: str | None = None
    share_type_name: str | None = None
    share_network_id: str | None = None
    availability_zone: str | None = None
    is_public: bool | None = None
    snapshot_id: str | None = None
    access_rules_status: str | None = None
    project_id: str | None = None
    created_at: str | None = None


class ShareSnapshot(SdkModel):
    id: str
    name: str | None = None
    status: str | None = None
    share_id: str | None = None
    size: int | None = None
    project_id: str | None = None
    created_at: str | None = None


class ShareNetwork(SdkModel):
    id: str
    name: str | None = None
    description: str | None = None
    neutron_net_id: str | None = None
    neutron_subnet_id: str | None = None
    project_id: str | None = None


class AccessRule(SdkModel):
    """No ``access_key``: for cephx it is the secret that grants access."""

    id: str
    access_type: str | None = None
    access_to: str | None = None
    access_level: str | None = None
    state: str | None = None
    created_at: str | None = None


class ExportLocation(SdkModel):
    id: str
    path: str | None = None
    is_preferred: bool | None = None
    is_admin: bool | None = None


class ShareFilters(Args):
    name: str | None = Field(default=None, max_length=255)
    status: str | None = Field(default=None, max_length=32)
    share_network_id: Uuid | None = None


def _owned_share(ctx: ExecutionContext, share_id: str) -> Any:
    share = _manila(ctx).get_share(share_id)
    ensure_owned(ctx, share, "project_id", "share")
    return share


def _get_snapshot(ctx: ExecutionContext, snapshot_id: str) -> Any:
    """A snapshot with its owner filled in.

    Manila returns a snapshot's ``project_id`` only from API microversion 2.17, and openstacksdk
    requests snapshots without a microversion. The owner is then taken from the parent share,
    whose ``project_id`` every microversion returns.
    """
    snap = _manila(ctx).get_share_snapshot(snapshot_id)
    if snap.project_id is None and snap.share_id:
        snap.project_id = _manila(ctx).get_share(snap.share_id).project_id
    return snap


def _owned_snapshot(ctx: ExecutionContext, snapshot_id: str) -> Any:
    snap = _get_snapshot(ctx, snapshot_id)
    ensure_owned(ctx, snap, "project_id", "share snapshot")
    return snap


def _export_locations(ctx: ExecutionContext, q: dict[str, Any], parent: str | None) -> Any:
    share = _owned_share(ctx, parent or "")
    # Administrator export paths are only for admins; members get them only by policy error.
    return [e for e in _manila(ctx).export_locations(share.id) if not getattr(e, "is_admin", False)]


REGISTRY.resource(
    ResourceDescriptor(
        SERVICE,
        "share",
        "Shares of the project.",
        Share,
        list_fn=lambda ctx, q, p: _manila(ctx).shares(**q),
        get_fn=lambda ctx, i, p: _manila(ctx).get_share(i),
        filters=ShareFilters,
        marker_supported=True,
        owner_attr="project_id",
    )
)
REGISTRY.resource(
    ResourceDescriptor(
        SERVICE,
        "share_snapshot",
        "Share snapshots of the project.",
        ShareSnapshot,
        list_fn=lambda ctx, q, p: _manila(ctx).share_snapshots(**q),
        get_fn=lambda ctx, i, p: _get_snapshot(ctx, i),
        marker_supported=True,
        owner_attr="project_id",
    )
)
REGISTRY.resource(
    ResourceDescriptor(
        SERVICE,
        "share_network",
        "Share networks of the project.",
        ShareNetwork,
        list_fn=lambda ctx, q, p: _manila(ctx).share_networks(**q),
        get_fn=lambda ctx, i, p: _manila(ctx).get_share_network(i),
        marker_supported=True,
        owner_attr="project_id",
    )
)
REGISTRY.resource(
    ResourceDescriptor(
        SERVICE,
        "access_rule",
        "Access rules of one share (who may mount it). Access keys are never returned.",
        AccessRule,
        list_fn=lambda ctx, q, p: _manila(ctx).access_rules(_owned_share(ctx, p or "").id),
        parent="share_id",
    )
)
REGISTRY.resource(
    ResourceDescriptor(
        SERVICE,
        "export_location",
        "Mount paths of one share.",
        ExportLocation,
        list_fn=_export_locations,
        parent="share_id",
    )
)


# --------------------------------------------------------------------------- operations


def _wait_share(
    ctx: ExecutionContext, op: str, share_id: str, wait: bool, targets: tuple[str, ...]
) -> ActionResult:
    share = _manila(ctx).get_share(share_id)
    final = share.status in targets
    if wait and not final:
        share, final = poll(
            lambda: _manila(ctx).get_share(share_id),
            lambda s: s.status in targets,
            lambda s: str(s.status).startswith("error"),
            wait_seconds(ctx),
        )
        if str(share.status).startswith("error"):
            raise ToolError(
                ErrorCategory.CONFLICT,
                f"The share went to {share.status}.",
                details={"share_id": share_id},
            )
        if not final:
            ctx.warn("Timed out waiting; the operation may still finish.")
    if not final:
        ctx.accepted()
    return ActionResult(
        operation=op,
        resource_type=f"{KIND}.share",
        resource_id=share.id,
        resource_name=share.name,
        state=share.status,
        final=final,
    )


class Wait(Args):
    wait: bool = Field(default=False, description="Poll until done, within the wait timeout.")


class CreateShareArgs(Wait):
    share_protocol: Literal["NFS", "CIFS", "CEPHFS", "GLUSTERFS", "HDFS", "MAPRFS"]
    size: int = Field(ge=1, description="GiB.")
    name: str | None = Field(default=None, max_length=255)
    description: str | None = Field(default=None, max_length=255)
    share_type: str | None = Field(default=None, max_length=255)
    share_network_id: Uuid | None = None
    availability_zone: str | None = Field(default=None, max_length=255)
    snapshot_id: Uuid | None = None


def _create_share(ctx: ExecutionContext, p: CreateShareArgs) -> ActionResult:
    if p.snapshot_id:
        _owned_snapshot(ctx, p.snapshot_id)
    if p.share_network_id:
        network = _manila(ctx).get_share_network(p.share_network_id)
        ensure_owned(ctx, network, "project_id", "share network")
    share = _manila(ctx).create_share(**p.model_dump(exclude_none=True, exclude={"wait"}))
    ctx.targets.append(share.id)
    return _wait_share(ctx, "shared-file-system.share.create", share.id, p.wait, ("available",))


class ShareRef(Args):
    share_id: Uuid


class ExtendShareArgs(ShareRef, Wait):
    new_size: int = Field(ge=1, description="GiB; must be larger than the current size.")


def _extend_share(ctx: ExecutionContext, p: ExtendShareArgs) -> ActionResult:
    share = _manila(ctx).get_share(p.share_id)
    if share.size is not None and p.new_size <= share.size:
        raise ToolError(
            ErrorCategory.INVALID_ARGUMENT,
            f"new_size must be larger than the current {share.size} GiB; shrinking can lose data.",
        )
    _manila(ctx).resize_share(p.share_id, p.new_size, no_shrink=True)
    return _wait_share(ctx, "shared-file-system.share.extend", p.share_id, p.wait, ("available",))


class DeleteShareArgs(ShareRef):
    pass


def _share_deps(ctx: ExecutionContext, p: ShareRef) -> list[str]:
    share = _manila(ctx).get_share(p.share_id)
    rules = count_upto(_manila(ctx).access_rules(p.share_id))
    # openstacksdk drops query keys it does not know (share_id here), so filter locally.
    snaps = count_upto(s for s in _manila(ctx).share_snapshots() if s.share_id == p.share_id)
    deps = [f"status: {share.status}, {share.size} GiB", f"{rules} access rule(s)"]
    if snaps != "0":
        deps.append(f"{snaps} snapshot(s); Manila refuses to delete a share with snapshots")
    return deps


def _delete_share(ctx: ExecutionContext, p: DeleteShareArgs) -> ActionResult:
    _manila(ctx).delete_share(p.share_id, ignore_missing=False)
    ctx.accepted()
    return ActionResult(
        operation="shared-file-system.share.delete",
        resource_type=f"{KIND}.share",
        resource_id=p.share_id,
        state="deleting",
        final=False,
    )


_share_target = owned_target(f"{KIND}.share", lambda c, i: _manila(c).get_share(i), "share_id")


class GrantAccessArgs(ShareRef):
    access_type: Literal["ip", "cert", "user", "cephx"]
    access_to: str = Field(
        min_length=1, max_length=255, description="IP or CIDR, certificate CN, user or cephx ID."
    )
    access_level: Literal["ro", "rw"] = "ro"

    @model_validator(mode="after")
    def _ip(self) -> GrantAccessArgs:
        if self.access_type == "ip":
            ipaddress.ip_network(self.access_to, strict=False)
        return self


def _grant_deps(ctx: ExecutionContext, p: GrantAccessArgs) -> list[str]:
    existing = [
        f"{r.access_type} {r.access_to} ({r.access_level})"
        for r in _manila(ctx).access_rules(p.share_id)
    ]
    deps = [f"existing rules: {', '.join(existing[:20]) or 'none'}"]
    if p.access_type == "ip" and ipaddress.ip_network(p.access_to, strict=False).prefixlen == 0:
        deps.insert(0, f"WARNING: {p.access_to} lets every reachable address mount the share")
    if p.access_level == "rw":
        deps.append("read-write: the grantee can change and delete data")
    return deps


def _grant(ctx: ExecutionContext, p: GrantAccessArgs) -> ActionResult:
    attrs = p.model_dump(exclude={"share_id"})
    rule = _manila(ctx).create_access_rule(p.share_id, **attrs)
    ctx.accepted()
    return ActionResult(
        operation="shared-file-system.access_rule.create",
        resource_type=f"{KIND}.access_rule",
        resource_id=rule.id,
        state=rule.state,
        final=False,
        detail={"share_id": p.share_id, "access_to": p.access_to, "access_level": p.access_level},
    )


class RevokeAccessArgs(ShareRef):
    access_rule_id: Uuid


def _revoke(ctx: ExecutionContext, p: RevokeAccessArgs) -> ActionResult:
    _manila(ctx).delete_access_rule(p.access_rule_id, p.share_id, ignore_missing=False)
    ctx.accepted()
    return ActionResult(
        operation="shared-file-system.access_rule.delete",
        resource_type=f"{KIND}.access_rule",
        resource_id=p.access_rule_id,
        state="queued_to_deny",
        final=False,
    )


def _revoke_deps(ctx: ExecutionContext, p: RevokeAccessArgs) -> list[str]:
    rule = _manila(ctx).get_access_rule(p.access_rule_id)
    # Manila's deny_access checks this too, but the preview must not show another share's rule.
    if rule.share_id != p.share_id:
        raise ToolError(
            ErrorCategory.NOT_FOUND,
            "The access rule does not belong to this share.",
            details={"share_id": p.share_id, "access_rule_id": p.access_rule_id},
        )
    return [f"revokes {rule.access_type} {rule.access_to} ({rule.access_level})"]


class CreateSnapshotArgs(ShareRef):
    name: str | None = Field(default=None, max_length=255)
    description: str | None = Field(default=None, max_length=255)


def _create_snapshot(ctx: ExecutionContext, p: CreateSnapshotArgs) -> ActionResult:
    snap = _manila(ctx).create_share_snapshot(**p.model_dump(exclude_none=True))
    ctx.targets.append(snap.id)
    ctx.accepted()
    return ActionResult(
        operation="shared-file-system.share_snapshot.create",
        resource_type=f"{KIND}.share_snapshot",
        resource_id=snap.id,
        resource_name=snap.name,
        state=snap.status,
        final=False,
    )


class SnapshotRef(Args):
    share_snapshot_id: Uuid


def _delete_snapshot(ctx: ExecutionContext, p: SnapshotRef) -> ActionResult:
    _manila(ctx).delete_share_snapshot(p.share_snapshot_id, ignore_missing=False)
    ctx.accepted()
    return ActionResult(
        operation="shared-file-system.share_snapshot.delete",
        resource_type=f"{KIND}.share_snapshot",
        resource_id=p.share_snapshot_id,
        state="deleting",
        final=False,
    )


for _op in (
    OperationDescriptor(
        SERVICE,
        "share",
        "create",
        "Create share",
        "Creates a share. It starts as creating; nobody can mount it until access is granted.",
        Risk.MEDIUM,
        CreateShareArgs,
        _create_share,
        consequences=("Creates a share that consumes share quota.",),
    ),
    OperationDescriptor(
        SERVICE,
        "share",
        "extend",
        "Extend share",
        "Grows a share. Shrinking is not offered.",
        Risk.MEDIUM,
        ExtendShareArgs,
        _extend_share,
        target=_share_target,
        consequences=("Shares cannot be shrunk again through this server.",),
    ),
    OperationDescriptor(
        SERVICE,
        "share",
        "delete",
        "Delete share",
        "Deletes a share and its data.",
        Risk.HIGH,
        DeleteShareArgs,
        _delete_share,
        target=_share_target,
        dependencies=_share_deps,
        consequences=("The share and its data are deleted permanently; clients lose the mount.",),
    ),
    OperationDescriptor(
        SERVICE,
        "access_rule",
        "create",
        "Grant share access",
        "Allows an IP range, certificate, user or cephx ID to mount a share.",
        Risk.HIGH,
        GrantAccessArgs,
        _grant,
        target=_share_target,
        dependencies=_grant_deps,
        consequences=("The grantee can mount the share and read (and with rw, change) its data.",),
    ),
    OperationDescriptor(
        SERVICE,
        "access_rule",
        "delete",
        "Revoke share access",
        "Removes an access rule from a share.",
        Risk.HIGH,
        RevokeAccessArgs,
        _revoke,
        target=_share_target,
        dependencies=_revoke_deps,
        consequences=("Clients using this rule lose access to the share.",),
    ),
    OperationDescriptor(
        SERVICE,
        "share_snapshot",
        "create",
        "Create share snapshot",
        "Snapshots a share.",
        Risk.MEDIUM,
        CreateSnapshotArgs,
        _create_snapshot,
        target=_share_target,
        consequences=("Creates a snapshot that consumes snapshot quota.",),
    ),
    OperationDescriptor(
        SERVICE,
        "share_snapshot",
        "delete",
        "Delete share snapshot",
        "Deletes a share snapshot.",
        Risk.HIGH,
        SnapshotRef,
        _delete_snapshot,
        target=owned_target(
            f"{KIND}.share_snapshot",
            _get_snapshot,
            "share_snapshot_id",
        ),
        consequences=("The snapshot is deleted permanently.",),
    ),
):
    REGISTRY.operation(_op)
