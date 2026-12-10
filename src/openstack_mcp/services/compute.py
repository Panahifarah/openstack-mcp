"""Nova (compute) adapter.

Risk assignments follow ADR-008: anything that powers off, interrupts, moves, rebuilds or
removes a server, or changes its network exposure, is HIGH.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from datetime import UTC
from typing import TYPE_CHECKING, Any, Literal

from pydantic import BaseModel, Field, model_validator

from openstack_mcp.core.errors import ErrorCategory, ToolError
from openstack_mcp.security.policy import Risk
from openstack_mcp.services.base import (
    REGISTRY,
    ActionResult,
    Args,
    NameOrId,
    OperationDescriptor,
    ResourceDescriptor,
    ResourceId,
    SdkModel,
    Uuid,
    ensure_owned,
    poll,
    wait_seconds,
)
from openstack_mcp.tools.spec import Target

if TYPE_CHECKING:
    from openstack_mcp.core.execution import ExecutionContext

SERVICE = "compute"

# --------------------------------------------------------------------------- models


class Server(SdkModel):
    id: str
    name: str | None = None
    status: str | None = None
    task_state: str | None = None
    vm_state: str | None = None
    power_state: int | None = None
    flavor: dict[str, Any] | None = Field(default=None, description="Flavor (name and sizes).")
    image: Any = Field(default=None, description="Image reference; empty when booted from volume.")
    addresses: dict[str, Any] | None = None
    key_name: str | None = None
    availability_zone: str | None = None
    security_groups: list[dict[str, Any]] | None = None
    attached_volumes: list[dict[str, Any]] | None = None
    metadata: dict[str, str] | None = None
    tags: list[str] | None = None
    is_locked: bool | None = None
    description: str | None = None
    fault: dict[str, Any] | None = None
    project_id: str | None = None
    user_id: str | None = None
    created_at: str | None = None
    updated_at: str | None = None
    launched_at: str | None = None
    compute_host: str | None = Field(default=None, description="Admin only.")
    hypervisor_hostname: str | None = Field(default=None, description="Admin only.")
    host_id: str | None = None


class Flavor(SdkModel):
    id: str
    name: str | None = None
    vcpus: int | None = None
    ram: int | None = Field(default=None, description="MiB.")
    disk: int | None = Field(default=None, description="GiB.")
    ephemeral: int | None = None
    swap: Any = None
    is_public: bool | None = None
    is_disabled: bool | None = None
    description: str | None = None
    extra_specs: dict[str, str] | None = None


class Keypair(SdkModel):
    name: str
    fingerprint: str | None = None
    type: str | None = None
    created_at: str | None = None
    user_id: str | None = None


class ServerGroup(SdkModel):
    id: str
    name: str | None = None
    policy: str | None = None
    policies: list[str] | None = None
    rules: dict[str, Any] | None = None
    member_ids: list[str] | None = None
    project_id: str | None = None


class AvailabilityZone(SdkModel):
    name: str
    state: dict[str, Any] | None = None
    hosts: dict[str, Any] | None = None


class Hypervisor(SdkModel):
    id: str
    name: str | None = None
    state: str | None = None
    status: str | None = None
    hypervisor_type: str | None = None
    host_ip: str | None = None
    vcpus: int | None = None
    vcpus_used: int | None = None
    memory_size: int | None = None
    memory_used: int | None = None
    local_disk_size: int | None = None
    local_disk_used: int | None = None
    running_vms: int | None = None


class ComputeService(SdkModel):
    id: str | None = None
    binary: str | None = None
    host: str | None = None
    availability_zone: str | None = None
    status: str | None = None
    state: str | None = None
    disabled_reason: str | None = None
    is_forced_down: bool | None = None
    updated_at: str | None = None


class Aggregate(SdkModel):
    id: Any = None
    name: str | None = None
    availability_zone: str | None = None
    hosts: list[str] | None = None
    metadata: dict[str, str] | None = None


class ServerInterface(SdkModel):
    port_id: str
    net_id: str | None = None
    mac_addr: str | None = None
    fixed_ips: list[dict[str, Any]] | None = None
    port_state: str | None = None


class VolumeAttachment(SdkModel):
    id: str | None = None
    volume_id: str | None = None
    device: str | None = None
    delete_on_termination: bool | None = None
    attachment_id: str | None = None


class Migration(SdkModel):
    id: Any = None
    server_id: str | None = None
    migration_type: str | None = None
    status: str | None = None
    source_compute: str | None = None
    dest_compute: str | None = None
    created_at: str | None = None
    updated_at: str | None = None
    project_id: str | None = None


class ServerAction(SdkModel):
    request_id: str
    action: str | None = None
    start_time: str | None = None
    user_id: str | None = None
    message: str | None = None


# --------------------------------------------------------------------------- filters


ServerStatus = Literal[
    "ACTIVE",
    "BUILD",
    "DELETED",
    "ERROR",
    "HARD_REBOOT",
    "MIGRATING",
    "PASSWORD",
    "PAUSED",
    "REBOOT",
    "REBUILD",
    "RESCUE",
    "RESIZE",
    "REVERT_RESIZE",
    "SHELVED",
    "SHELVED_OFFLOADED",
    "SHUTOFF",
    "SOFT_DELETED",
    "SUSPENDED",
    "UNKNOWN",
    "VERIFY_RESIZE",
]


class ServerFilters(Args):
    name: str | None = Field(
        default=None, max_length=255, description="Regular expression on name."
    )
    status: ServerStatus | None = None
    flavor: ResourceId | None = Field(default=None, description="Flavor ID.")
    image: ResourceId | None = Field(default=None, description="Image ID.")
    availability_zone: str | None = Field(default=None, max_length=255)
    ipv4_address: str | None = Field(default=None, max_length=64, description="Regex on IPv4.")
    tags: str | None = Field(
        default=None, max_length=255, description="Comma-separated; all must match."
    )
    changes_since: str | None = Field(default=None, max_length=64, description="ISO 8601 time.")
    sort_key: Literal["created_at", "updated_at", "name", "status", "launched_at"] | None = None
    sort_dir: Literal["asc", "desc"] | None = None


class FlavorFilters(Args):
    min_ram: int | None = Field(default=None, ge=0)
    min_disk: int | None = Field(default=None, ge=0)
    is_public: bool | None = None


class ComputeServiceFilters(Args):
    binary: str | None = Field(default=None, max_length=64)
    host: str | None = Field(default=None, max_length=255)


class HypervisorFilters(Args):
    hypervisor_hostname_pattern: str | None = Field(default=None, max_length=255)


class MigrationFilters(Args):
    status: str | None = Field(default=None, max_length=32)
    migration_type: Literal["live-migration", "migration", "resize", "evacuation"] | None = None
    server_id: Uuid | None = None


# --------------------------------------------------------------------------- resources


def _servers(ctx: ExecutionContext, q: dict[str, Any], parent: str | None) -> Any:
    return ctx.conn.compute.servers(details=True, **q)


REGISTRY.resource(
    ResourceDescriptor(
        SERVICE,
        "server",
        "Virtual machine instances in the project.",
        Server,
        list_fn=_servers,
        get_fn=lambda ctx, i, p: ctx.conn.compute.get_server(i),
        filters=ServerFilters,
        marker_supported=True,
        owner_attr="project_id",
    )
)
REGISTRY.resource(
    ResourceDescriptor(
        SERVICE,
        "flavor",
        "Instance sizes (vCPU, RAM, disk) available to the project.",
        Flavor,
        list_fn=lambda ctx, q, p: ctx.conn.compute.flavors(details=True, **q),
        get_fn=lambda ctx, i, p: ctx.conn.compute.get_flavor(i),
        filters=FlavorFilters,
        marker_supported=True,
    )
)
REGISTRY.resource(
    ResourceDescriptor(
        SERVICE,
        "keypair",
        "SSH key pairs of the current user (public data only).",
        Keypair,
        list_fn=lambda ctx, q, p: ctx.conn.compute.keypairs(**q),
        get_fn=lambda ctx, i, p: ctx.conn.compute.get_keypair(i),
        marker_supported=True,
    )
)
REGISTRY.resource(
    ResourceDescriptor(
        SERVICE,
        "server_group",
        "Server groups (affinity and anti-affinity policies).",
        ServerGroup,
        list_fn=lambda ctx, q, p: ctx.conn.compute.server_groups(**q),
        get_fn=lambda ctx, i, p: ctx.conn.compute.get_server_group(i),
        marker_supported=True,
        owner_attr="project_id",
    )
)
REGISTRY.resource(
    ResourceDescriptor(
        SERVICE,
        "availability_zone",
        "Compute availability zones.",
        AvailabilityZone,
        list_fn=lambda ctx, q, p: ctx.conn.compute.availability_zones(details=False),
    )
)
REGISTRY.resource(
    ResourceDescriptor(
        SERVICE,
        "hypervisor",
        "Hypervisors and their capacity (admin).",
        Hypervisor,
        list_fn=lambda ctx, q, p: ctx.conn.compute.hypervisors(details=True, **q),
        get_fn=lambda ctx, i, p: ctx.conn.compute.get_hypervisor(i),
        filters=HypervisorFilters,
        marker_supported=True,
        typical_role="admin",
    )
)
REGISTRY.resource(
    ResourceDescriptor(
        SERVICE,
        "compute_service",
        "Nova services per host (admin).",
        ComputeService,
        list_fn=lambda ctx, q, p: ctx.conn.compute.services(**q),
        filters=ComputeServiceFilters,
        typical_role="admin",
    )
)
REGISTRY.resource(
    ResourceDescriptor(
        SERVICE,
        "aggregate",
        "Host aggregates (admin).",
        Aggregate,
        list_fn=lambda ctx, q, p: ctx.conn.compute.aggregates(),
        get_fn=lambda ctx, i, p: ctx.conn.compute.get_aggregate(i),
        typical_role="admin",
    )
)
REGISTRY.resource(
    ResourceDescriptor(
        SERVICE,
        "migration",
        "Server migrations (admin).",
        Migration,
        list_fn=lambda ctx, q, p: ctx.conn.compute.migrations(**q),
        filters=MigrationFilters,
        typical_role="admin",
    )
)


def _owned_server(ctx: ExecutionContext, server_id: str) -> Any:
    server = ctx.conn.compute.get_server(server_id)
    ensure_owned(ctx, server, "project_id", "server")
    return server


_UUID = re.compile(r"^[0-9a-fA-F]{8}-?([0-9a-fA-F]{4}-?){3}[0-9a-fA-F]{12}$")


def _owned_volume(ctx: ExecutionContext, volume_id: str) -> None:
    ensure_owned(ctx, ctx.conn.block_storage.get_volume(volume_id), "project_id", "volume")


def _owned_security_group(ctx: ExecutionContext, name_or_id: str) -> None:
    """Nova takes a name or ID; with an admin token either could name another project's group."""
    if _UUID.match(name_or_id):
        sg = ctx.conn.network.get_security_group(name_or_id)
    else:
        found = list(ctx.conn.network.security_groups(name=name_or_id, project_id=ctx.project_id))
        if len(found) != 1:
            raise ToolError(
                ErrorCategory.NOT_FOUND if not found else ErrorCategory.INVALID_ARGUMENT,
                f"Security group {name_or_id!r} "
                + ("is not in this project." if not found else "is ambiguous; give its ID."),
            )
        sg = found[0]
    ensure_owned(ctx, sg, "project_id", "security group")


def _check_boot_sources(ctx: ExecutionContext, p: CreateServerArgs) -> None:
    """Refuse another project's volume, port, private network, group or security group."""
    if p.boot_volume_id:
        _owned_volume(ctx, p.boot_volume_id)
    for network_id in p.network_ids:
        net = ctx.conn.network.get_network(network_id)
        if not (net.is_shared or net.is_router_external):
            ensure_owned(ctx, net, "project_id", "network")
    for port_id in p.port_ids:
        ensure_owned(ctx, ctx.conn.network.get_port(port_id), "project_id", "port")
    if p.server_group_id:
        group = ctx.conn.compute.get_server_group(p.server_group_id)
        ensure_owned(ctx, group, "project_id", "server group")
    for name in p.security_groups:
        _owned_security_group(ctx, name)


REGISTRY.resource(
    ResourceDescriptor(
        SERVICE,
        "server_interface",
        "Network interfaces (ports) attached to a server.",
        ServerInterface,
        list_fn=lambda ctx, q, p: ctx.conn.compute.server_interfaces(_owned_server(ctx, p or "")),
        parent="server_id",
    )
)
REGISTRY.resource(
    ResourceDescriptor(
        SERVICE,
        "volume_attachment",
        "Volumes attached to a server.",
        VolumeAttachment,
        list_fn=lambda ctx, q, p: ctx.conn.compute.volume_attachments(_owned_server(ctx, p or "")),
        parent="server_id",
    )
)
REGISTRY.resource(
    ResourceDescriptor(
        SERVICE,
        "server_action",
        "Action history (instance actions) of a server.",
        ServerAction,
        list_fn=lambda ctx, q, p: ctx.conn.compute.server_actions(_owned_server(ctx, p or "")),
        parent="server_id",
    )
)

# --------------------------------------------------------------------------- operations


class ServerRef(Args):
    server_id: Uuid = Field(description="Server UUID. Writes take IDs only, never names.")


class WaitArgs(Args):
    wait: bool = Field(
        default=False,
        description="Poll until the final state (bounded by the server's wait timeout).",
    )


def server_target(ctx: ExecutionContext, params: Any) -> Target:
    server = _owned_server(ctx, params.server_id)
    return Target(type="server", id=server.id, name=server.name)


def _server_dependencies(ctx: ExecutionContext, params: Any) -> list[str]:
    server = ctx.conn.compute.get_server(params.server_id)
    deps = [f"status: {server.status}"]
    for vol in server.attached_volumes or []:
        deleted = vol.get("delete_on_termination")
        deps.append(
            f"attached volume {vol.get('id')}"
            + (" (deleted with the server)" if deleted else " (kept, becomes available)")
        )
    for net, addrs in (server.addresses or {}).items():
        for addr in addrs:
            kind = addr.get("OS-EXT-IPS:type", "fixed")
            deps.append(f"{kind} address {addr.get('addr')} on {net}")
    if server.is_locked:
        deps.append("the server is locked; the operation will fail unless unlocked")
    return deps


def _action_result(
    ctx: ExecutionContext,
    op: str,
    server_id: str,
    wait: bool,
    target_status: str | tuple[str, ...] | None,
    detail: dict[str, Any] | None = None,
    sync_done: Callable[[Any], bool] | None = None,
) -> ActionResult:
    """Report the server after an action.

    ``final`` is true only when the target state was observed: immediately for synchronous
    API changes (``sync_done``), or by bounded polling when ``wait`` is set.
    """
    server = ctx.conn.compute.get_server(server_id)
    final = bool(sync_done and sync_done(server))
    targets = (target_status,) if isinstance(target_status, str) else target_status
    if wait and targets and not final:
        server, final = poll(
            lambda: ctx.conn.compute.get_server(server_id),
            lambda s: s.status in targets and not s.task_state,
            lambda s: s.status == "ERROR",
            wait_seconds(ctx),
        )
        if server.status == "ERROR":
            fault = (server.fault or {}).get("message", "no fault message")
            raise ToolError(
                ErrorCategory.CONFLICT,
                f"The server went to ERROR: {fault}",
                details={"server_id": server_id},
            )
        if not final:
            wanted = " or ".join(targets)
            ctx.warn(f"Timed out waiting for {wanted}; the operation may still finish.")
    if not final:
        ctx.accepted()
    return ActionResult(
        operation=op,
        resource_type="compute.server",
        resource_id=server.id,
        resource_name=server.name,
        state=server.status,
        final=final,
        detail=detail or {},
    )


class SimpleServerAction(ServerRef, WaitArgs):
    pass


def _simple(
    action: str,
    title: str,
    risk: Risk,
    call: Callable[[Any, str], Any],
    target_status: str | tuple[str, ...] | None,
    consequences: tuple[str, ...],
    sync_done: Callable[[Any], bool] | None = None,
) -> OperationDescriptor:
    key = f"compute.server.{action}"

    def run(ctx: ExecutionContext, p: SimpleServerAction) -> ActionResult:
        call(ctx.conn.compute, p.server_id)
        return _action_result(ctx, key, p.server_id, p.wait, target_status, sync_done=sync_done)

    return REGISTRY.operation(
        OperationDescriptor(
            SERVICE,
            "server",
            action,
            title,
            consequences[0],
            risk,
            SimpleServerAction,
            run,
            target=server_target,
            consequences=consequences,
            dependencies=_server_dependencies if risk == Risk.HIGH else None,
        )
    )


_simple(
    "start",
    "Start server",
    Risk.LOW,
    lambda c, s: c.start_server(s),
    "ACTIVE",
    ("Powers on a stopped server.",),
)
_simple(
    "stop",
    "Stop server",
    Risk.HIGH,
    lambda c, s: c.stop_server(s),
    "SHUTOFF",
    ("Powers off the server; running workloads stop and unsaved data may be lost.",),
)
_simple(
    "pause",
    "Pause server",
    Risk.HIGH,
    lambda c, s: c.pause_server(s),
    "PAUSED",
    ("Freezes the server in memory; it stops responding until unpaused.",),
)
_simple(
    "unpause",
    "Unpause server",
    Risk.LOW,
    lambda c, s: c.unpause_server(s),
    "ACTIVE",
    ("Resumes a paused server.",),
)
_simple(
    "suspend",
    "Suspend server",
    Risk.HIGH,
    lambda c, s: c.suspend_server(s),
    "SUSPENDED",
    ("Saves the server's memory to disk and stops it; it stops responding.",),
)
_simple(
    "resume",
    "Resume server",
    Risk.LOW,
    lambda c, s: c.resume_server(s),
    "ACTIVE",
    ("Resumes a suspended server.",),
)
_simple(
    "lock",
    "Lock server",
    Risk.LOW,
    lambda c, s: c.lock_server(s),
    None,
    ("Prevents non-admin users from changing the server.",),
    sync_done=lambda s: s.is_locked is True,
)
_simple(
    "unlock",
    "Unlock server",
    Risk.LOW,
    lambda c, s: c.unlock_server(s),
    None,
    ("Allows changes to the server again.",),
    sync_done=lambda s: s.is_locked is False,
)
_simple(
    "shelve",
    "Shelve server",
    Risk.HIGH,
    lambda c, s: c.shelve_server(s),
    ("SHELVED", "SHELVED_OFFLOADED"),
    ("Stops the server and snapshots it; it may be offloaded from its host.",),
)
_simple(
    "shelve_offload",
    "Offload shelved server",
    Risk.HIGH,
    lambda c, s: c.shelve_offload_server(s),
    "SHELVED_OFFLOADED",
    ("Frees the host resources of a shelved server; unshelving may place it elsewhere.",),
)
_simple(
    "unshelve",
    "Unshelve server",
    Risk.LOW,
    lambda c, s: c.unshelve_server(s),
    "ACTIVE",
    ("Restores a shelved server.",),
)
_simple(
    "unrescue",
    "Unrescue server",
    Risk.LOW,
    lambda c, s: c.unrescue_server(s),
    "ACTIVE",
    ("Returns a rescued server to normal operation (reboots it).",),
)
_simple(
    "confirm_resize",
    "Confirm resize",
    Risk.MEDIUM,
    lambda c, s: c.confirm_server_resize(s),
    "ACTIVE",
    ("Finalizes a resize; the old flavor allocation is released.",),
)
_simple(
    "revert_resize",
    "Revert resize",
    Risk.MEDIUM,
    lambda c, s: c.revert_server_resize(s),
    "ACTIVE",
    ("Returns a resized server to its previous flavor.",),
)


class RebootArgs(ServerRef, WaitArgs):
    reboot_type: Literal["SOFT", "HARD"] = Field(
        default="SOFT", description="SOFT asks the guest OS; HARD power-cycles."
    )


def _reboot(ctx: ExecutionContext, p: RebootArgs) -> ActionResult:
    ctx.conn.compute.reboot_server(p.server_id, p.reboot_type)
    return _action_result(ctx, "compute.server.reboot", p.server_id, p.wait, "ACTIVE")


REGISTRY.operation(
    OperationDescriptor(
        SERVICE,
        "server",
        "reboot",
        "Reboot server",
        "Restarts the server; services on it are interrupted.",
        Risk.HIGH,
        RebootArgs,
        _reboot,
        target=server_target,
        dependencies=_server_dependencies,
    )
)


class DeleteServerArgs(ServerRef, WaitArgs):
    pass


def _delete_server(ctx: ExecutionContext, p: DeleteServerArgs) -> ActionResult:
    server = ctx.conn.compute.get_server(p.server_id)
    ctx.conn.compute.delete_server(server, ignore_missing=False)
    final = False
    if p.wait:
        try:
            ctx.conn.compute.wait_for_delete(server, wait=wait_seconds(ctx))
            final = True
        except Exception:  # noqa: BLE001 - timeout or late error: report as not final
            ctx.warn("Deletion was requested but not confirmed within the wait timeout.")
    if not final:
        ctx.accepted()
    return ActionResult(
        operation="compute.server.delete",
        resource_type="compute.server",
        resource_id=server.id,
        resource_name=server.name,
        state="DELETED" if final else server.status,
        final=final,
    )


REGISTRY.operation(
    OperationDescriptor(
        SERVICE,
        "server",
        "delete",
        "Delete server",
        "Permanently deletes the server.",
        Risk.HIGH,
        DeleteServerArgs,
        _delete_server,
        target=server_target,
        dependencies=_server_dependencies,
        consequences=(
            "Permanently deletes the server and its ephemeral disks.",
            "Volumes marked delete_on_termination are deleted with it.",
            "Fixed IP addresses are released; floating IPs are disassociated, not deleted.",
        ),
    )
)


class ResizeArgs(ServerRef, WaitArgs):
    flavor_id: ResourceId = Field(description="Target flavor ID.")


def _resize(ctx: ExecutionContext, p: ResizeArgs) -> ActionResult:
    flavor = ctx.conn.compute.get_flavor(p.flavor_id)
    ctx.conn.compute.resize_server(p.server_id, flavor)
    result = _action_result(ctx, "compute.server.resize", p.server_id, p.wait, "VERIFY_RESIZE")
    result.detail["next_step"] = (
        "Check the server, then run compute.server.confirm_resize or revert_resize."
    )
    return result


def _resize_deps(ctx: ExecutionContext, p: ResizeArgs) -> list[str]:
    deps = _server_dependencies(ctx, p)
    flavor = ctx.conn.compute.get_flavor(p.flavor_id)
    deps.append(
        f"target flavor {flavor.name}: {flavor.vcpus} vCPU, {flavor.ram} MiB, {flavor.disk} GiB"
    )
    return deps


REGISTRY.operation(
    OperationDescriptor(
        SERVICE,
        "server",
        "resize",
        "Resize server",
        "Changes the server's flavor.",
        Risk.HIGH,
        ResizeArgs,
        _resize,
        target=server_target,
        dependencies=_resize_deps,
        consequences=(
            "The server is stopped and restarted, possibly on another host.",
            "The resize must then be confirmed or reverted.",
        ),
    )
)


class RebuildArgs(ServerRef, WaitArgs):
    image_id: Uuid = Field(description="Image to rebuild from.")


def _rebuild(ctx: ExecutionContext, p: RebuildArgs) -> ActionResult:
    ctx.conn.compute.rebuild_server(p.server_id, p.image_id)
    return _action_result(ctx, "compute.server.rebuild", p.server_id, p.wait, "ACTIVE")


REGISTRY.operation(
    OperationDescriptor(
        SERVICE,
        "server",
        "rebuild",
        "Rebuild server",
        "Reinstalls the server from an image.",
        Risk.HIGH,
        RebuildArgs,
        _rebuild,
        target=server_target,
        dependencies=_server_dependencies,
        consequences=("All data on the root disk is replaced by the image.",),
    )
)


class RescueArgs(ServerRef, WaitArgs):
    image_id: Uuid | None = Field(
        default=None, description="Rescue image; default is the server's."
    )


def _rescue(ctx: ExecutionContext, p: RescueArgs) -> ActionResult:
    # admin_pass is deliberately never set or returned.
    ctx.conn.compute.rescue_server(p.server_id, image=p.image_id)
    return _action_result(ctx, "compute.server.rescue", p.server_id, p.wait, "RESCUE")


REGISTRY.operation(
    OperationDescriptor(
        SERVICE,
        "server",
        "rescue",
        "Rescue server",
        "Boots the server from a rescue image.",
        Risk.HIGH,
        RescueArgs,
        _rescue,
        target=server_target,
        dependencies=_server_dependencies,
        consequences=("The server is rebooted into a rescue system; normal services stop.",),
    )
)


class MigrateArgs(ServerRef, WaitArgs):
    live: bool = Field(default=False, description="Live-migrate instead of cold migration.")
    host: str | None = Field(default=None, max_length=255, description="Target host (admin).")
    block_migration: Literal["auto"] | bool = "auto"


def _migrate(ctx: ExecutionContext, p: MigrateArgs) -> ActionResult:
    if p.live:
        ctx.conn.compute.live_migrate_server(
            p.server_id, host=p.host, block_migration=p.block_migration
        )
        return _action_result(ctx, "compute.server.migrate", p.server_id, p.wait, "ACTIVE")
    ctx.conn.compute.migrate_server(p.server_id, host=p.host)
    return _action_result(ctx, "compute.server.migrate", p.server_id, p.wait, "VERIFY_RESIZE")


REGISTRY.operation(
    OperationDescriptor(
        SERVICE,
        "server",
        "migrate",
        "Migrate server",
        "Moves the server to another host.",
        Risk.HIGH,
        MigrateArgs,
        _migrate,
        target=server_target,
        dependencies=_server_dependencies,
        typical_role="admin",
        consequences=(
            "Cold migration stops the server; live migration may briefly pause it.",
            "Cold migration must then be confirmed (confirm_resize).",
        ),
    )
)


class SnapshotArgs(ServerRef):
    name: str = Field(min_length=1, max_length=255, description="Name of the new image.")


def _snapshot(ctx: ExecutionContext, p: SnapshotArgs) -> ActionResult:
    image = ctx.conn.compute.create_server_image(p.server_id, p.name, wait=False)
    ctx.accepted()
    return ActionResult(
        operation="compute.server.create_image",
        resource_type="image.image",
        resource_id=getattr(image, "id", None),
        resource_name=p.name,
        state=getattr(image, "status", None),
        final=False,
        detail={"server_id": p.server_id},
    )


REGISTRY.operation(
    OperationDescriptor(
        SERVICE,
        "server",
        "create_image",
        "Snapshot server",
        "Creates an image (snapshot) of the server.",
        Risk.MEDIUM,
        SnapshotArgs,
        _snapshot,
        target=server_target,
        consequences=("Creates a new image that consumes image storage quota.",),
    )
)


class MetadataArgs(ServerRef):
    metadata: dict[str, str] = Field(
        min_length=1, max_length=64, description="Keys and values to set (merged)."
    )


def _set_metadata(ctx: ExecutionContext, p: MetadataArgs) -> ActionResult:
    ctx.conn.compute.set_server_metadata(p.server_id, **p.metadata)
    server = ctx.conn.compute.get_server(p.server_id)
    return ActionResult(
        operation="compute.server.set_metadata",
        resource_type="compute.server",
        resource_id=server.id,
        resource_name=server.name,
        state=server.status,
        final=True,
        detail={"metadata": server.metadata},
    )


REGISTRY.operation(
    OperationDescriptor(
        SERVICE,
        "server",
        "set_metadata",
        "Set server metadata",
        "Sets metadata keys on the server.",
        Risk.LOW,
        MetadataArgs,
        _set_metadata,
        target=server_target,
        idempotent=True,
    )
)


class MetadataKeysArgs(ServerRef):
    keys: list[str] = Field(min_length=1, max_length=64)


def _delete_metadata(ctx: ExecutionContext, p: MetadataKeysArgs) -> ActionResult:
    ctx.conn.compute.delete_server_metadata(p.server_id, p.keys)
    return ActionResult(
        operation="compute.server.delete_metadata",
        resource_type="compute.server",
        resource_id=p.server_id,
        final=True,
        detail={"removed_keys": p.keys},
    )


REGISTRY.operation(
    OperationDescriptor(
        SERVICE,
        "server",
        "delete_metadata",
        "Delete server metadata keys",
        "Removes metadata keys from the server.",
        Risk.LOW,
        MetadataKeysArgs,
        _delete_metadata,
        target=server_target,
        idempotent=True,
    )
)


class SecurityGroupArgs(ServerRef):
    security_group: NameOrId


def _add_sg(ctx: ExecutionContext, p: SecurityGroupArgs) -> ActionResult:
    _owned_security_group(ctx, p.security_group)
    ctx.conn.compute.add_security_group_to_server(p.server_id, p.security_group)
    return ActionResult(
        operation="compute.server.add_security_group",
        resource_type="compute.server",
        resource_id=p.server_id,
        final=True,
        detail={"security_group": p.security_group},
    )


def _remove_sg(ctx: ExecutionContext, p: SecurityGroupArgs) -> ActionResult:
    ctx.conn.compute.remove_security_group_from_server(p.server_id, p.security_group)
    return ActionResult(
        operation="compute.server.remove_security_group",
        resource_type="compute.server",
        resource_id=p.server_id,
        final=True,
        detail={"security_group": p.security_group},
    )


REGISTRY.operation(
    OperationDescriptor(
        SERVICE,
        "server",
        "add_security_group",
        "Add security group to server",
        "Applies a security group to all ports of the server.",
        Risk.HIGH,
        SecurityGroupArgs,
        _add_sg,
        target=server_target,
        dependencies=_server_dependencies,
        consequences=("The group's rules start allowing traffic to the server immediately.",),
    )
)
REGISTRY.operation(
    OperationDescriptor(
        SERVICE,
        "server",
        "remove_security_group",
        "Remove security group from server",
        "Removes a security group from all ports of the server.",
        Risk.HIGH,
        SecurityGroupArgs,
        _remove_sg,
        target=server_target,
        dependencies=_server_dependencies,
        consequences=("Traffic allowed only by this group is blocked immediately.",),
    )
)


class DetachVolumeArgs(ServerRef):
    volume_id: Uuid


class AttachVolumeArgs(DetachVolumeArgs):
    device: str | None = Field(
        default=None, max_length=64, description="e.g. /dev/vdb; usually auto."
    )


def _attach(ctx: ExecutionContext, p: AttachVolumeArgs) -> ActionResult:
    _owned_volume(ctx, p.volume_id)
    attrs: dict[str, Any] = {}
    if p.device:
        attrs["device"] = p.device
    att = ctx.conn.compute.create_volume_attachment(p.server_id, volume=p.volume_id, **attrs)
    ctx.accepted()
    return ActionResult(
        operation="compute.server.attach_volume",
        resource_type="compute.server",
        resource_id=p.server_id,
        final=False,
        detail={"volume_id": p.volume_id, "device": getattr(att, "device", None)},
    )


def _detach(ctx: ExecutionContext, p: DetachVolumeArgs) -> ActionResult:
    ctx.conn.compute.delete_volume_attachment(p.server_id, p.volume_id, ignore_missing=False)
    ctx.accepted()
    return ActionResult(
        operation="compute.server.detach_volume",
        resource_type="compute.server",
        resource_id=p.server_id,
        final=False,
        detail={"volume_id": p.volume_id},
    )


REGISTRY.operation(
    OperationDescriptor(
        SERVICE,
        "server",
        "attach_volume",
        "Attach volume",
        "Attaches a volume to the server.",
        Risk.MEDIUM,
        AttachVolumeArgs,
        _attach,
        target=server_target,
    )
)
REGISTRY.operation(
    OperationDescriptor(
        SERVICE,
        "server",
        "detach_volume",
        "Detach volume",
        "Detaches a volume from the server.",
        Risk.HIGH,
        DetachVolumeArgs,
        _detach,
        target=server_target,
        dependencies=_server_dependencies,
        consequences=("The guest loses the disk immediately; unflushed writes may be lost.",),
    )
)


class ConsoleOutputArgs(ServerRef):
    length: int = Field(default=100, ge=1, le=1000, description="Number of last lines.")


class ConsoleUrlArgs(ServerRef):
    console_type: Literal["novnc", "spice-html5", "serial", "rdp-html5"] = "novnc"


def _console_url(ctx: ExecutionContext, p: ConsoleUrlArgs) -> ActionResult:
    data = ctx.conn.compute.get_server_console_url(p.server_id, p.console_type) or {}
    return ActionResult(
        operation="compute.server.get_console_url",
        resource_type="compute.server",
        resource_id=p.server_id,
        final=True,
        detail={"type": data.get("type"), "url": data.get("url")},
    )


REGISTRY.operation(
    OperationDescriptor(
        SERVICE,
        "server",
        "get_console_url",
        "Get console URL",
        "Creates a time-limited remote console URL for the server.",
        Risk.MEDIUM,
        ConsoleUrlArgs,
        _console_url,
        target=server_target,
        consequences=("The URL grants interactive console access to whoever holds it.",),
    )
)


class CreateServerArgs(WaitArgs):
    name: str = Field(min_length=1, max_length=255)
    flavor_id: ResourceId
    image_id: Uuid | None = Field(default=None, description="Boot image. Omit with boot_volume_id.")
    boot_volume_id: Uuid | None = Field(default=None, description="Boot from an existing volume.")
    network_ids: list[Uuid] = Field(default_factory=list, max_length=16)
    port_ids: list[Uuid] = Field(default_factory=list, max_length=16)
    key_name: str | None = Field(default=None, max_length=255)
    security_groups: list[str] = Field(default_factory=list, max_length=16)
    availability_zone: str | None = Field(default=None, max_length=255)
    server_group_id: Uuid | None = None
    metadata: dict[str, str] = Field(default_factory=dict, max_length=64)
    user_data: str | None = Field(
        default=None, max_length=65535, description="cloud-init data (base64-encoded)."
    )

    @model_validator(mode="after")
    def _boot_source(self) -> CreateServerArgs:
        if (self.image_id is None) == (self.boot_volume_id is None):
            raise ValueError("give exactly one of image_id or boot_volume_id")
        return self


def _create_server(ctx: ExecutionContext, p: CreateServerArgs) -> ActionResult:
    _check_boot_sources(ctx, p)
    attrs: dict[str, Any] = {"name": p.name, "flavor_id": p.flavor_id}
    if p.image_id:
        attrs["image_id"] = p.image_id
    else:
        attrs["block_device_mapping"] = [
            {
                "boot_index": 0,
                "uuid": p.boot_volume_id,
                "source_type": "volume",
                "destination_type": "volume",
                "delete_on_termination": False,
            }
        ]
    networks = [{"uuid": n} for n in p.network_ids] + [{"port": x} for x in p.port_ids]
    if networks:
        attrs["networks"] = networks
    for key in ("key_name", "availability_zone", "user_data"):
        value = getattr(p, key)
        if value:
            attrs[key] = value
    if p.security_groups:
        attrs["security_groups"] = [{"name": s} for s in p.security_groups]
    if p.metadata:
        attrs["metadata"] = p.metadata
    if p.server_group_id:
        attrs["scheduler_hints"] = {"group": p.server_group_id}
    server = ctx.conn.compute.create_server(**attrs)
    ctx.targets.append(server.id)
    return _action_result(ctx, "compute.server.create", server.id, p.wait, "ACTIVE")


REGISTRY.operation(
    OperationDescriptor(
        SERVICE,
        "server",
        "create",
        "Create server",
        "Boots a new server.",
        Risk.MEDIUM,
        CreateServerArgs,
        _create_server,
        consequences=("Creates a server that consumes compute quota and starts billing.",),
    )
)


class ImportKeypairArgs(Args):
    name: str = Field(min_length=1, max_length=255, pattern=r"^[A-Za-z0-9_. @-]+$")
    public_key: str = Field(
        min_length=20,
        max_length=16384,
        description="OpenSSH public key. Private keys are never generated here.",
    )


def _import_keypair(ctx: ExecutionContext, p: ImportKeypairArgs) -> ActionResult:
    if "PRIVATE KEY" in p.public_key:
        raise ToolError(
            ErrorCategory.INVALID_ARGUMENT, "That is a private key; give the public key."
        )
    kp = ctx.conn.compute.create_keypair(name=p.name, public_key=p.public_key)
    return ActionResult(
        operation="compute.keypair.import",
        resource_type="compute.keypair",
        resource_id=kp.name,
        resource_name=kp.name,
        final=True,
        detail={"fingerprint": kp.fingerprint},
    )


REGISTRY.operation(
    OperationDescriptor(
        SERVICE,
        "keypair",
        "import",
        "Import key pair",
        "Registers an existing SSH public key.",
        Risk.LOW,
        ImportKeypairArgs,
        _import_keypair,
    )
)


class KeypairRef(Args):
    name: str = Field(min_length=1, max_length=255, pattern=r"^[A-Za-z0-9_. @-]+$")


def _keypair_target(ctx: ExecutionContext, p: KeypairRef) -> Target:
    kp = ctx.conn.compute.get_keypair(p.name)
    return Target(type="keypair", id=kp.name, name=kp.name)


def _delete_keypair(ctx: ExecutionContext, p: KeypairRef) -> ActionResult:
    ctx.conn.compute.delete_keypair(p.name, ignore_missing=False)
    return ActionResult(
        operation="compute.keypair.delete",
        resource_type="compute.keypair",
        resource_id=p.name,
        final=True,
    )


REGISTRY.operation(
    OperationDescriptor(
        SERVICE,
        "keypair",
        "delete",
        "Delete key pair",
        "Deletes an SSH key pair.",
        Risk.HIGH,
        KeypairRef,
        _delete_keypair,
        target=_keypair_target,
        consequences=(
            "New servers can no longer use this key; existing servers keep their injected key.",
        ),
    )
)


class CreateServerGroupArgs(Args):
    name: str = Field(min_length=1, max_length=255)
    policy: Literal["affinity", "anti-affinity", "soft-affinity", "soft-anti-affinity"]


def _create_group(ctx: ExecutionContext, p: CreateServerGroupArgs) -> ActionResult:
    group = ctx.conn.compute.create_server_group(name=p.name, policy=p.policy)
    return ActionResult(
        operation="compute.server_group.create",
        resource_type="compute.server_group",
        resource_id=group.id,
        resource_name=group.name,
        final=True,
    )


REGISTRY.operation(
    OperationDescriptor(
        SERVICE,
        "server_group",
        "create",
        "Create server group",
        "Creates a server group with a placement policy.",
        Risk.LOW,
        CreateServerGroupArgs,
        _create_group,
    )
)


class ServerGroupRef(Args):
    server_group_id: Uuid


def _group_target(ctx: ExecutionContext, p: ServerGroupRef) -> Target:
    group = ctx.conn.compute.get_server_group(p.server_group_id)
    ensure_owned(ctx, group, "project_id", "server group")
    return Target(type="server_group", id=group.id, name=group.name)


def _delete_group(ctx: ExecutionContext, p: ServerGroupRef) -> ActionResult:
    ctx.conn.compute.delete_server_group(p.server_group_id, ignore_missing=False)
    return ActionResult(
        operation="compute.server_group.delete",
        resource_type="compute.server_group",
        resource_id=p.server_group_id,
        final=True,
    )


REGISTRY.operation(
    OperationDescriptor(
        SERVICE,
        "server_group",
        "delete",
        "Delete server group",
        "Deletes a server group.",
        Risk.HIGH,
        ServerGroupRef,
        _delete_group,
        target=_group_target,
        consequences=("Member servers keep running but lose the group's placement policy.",),
    )
)

# --------------------------------------------------------------------------- read helpers


class ConsoleOutput(BaseModel):
    server_id: str
    lines: int
    output: str


def console_output(ctx: ExecutionContext, p: ConsoleOutputArgs) -> ConsoleOutput:
    _owned_server(ctx, p.server_id)
    data = ctx.conn.compute.get_server_console_output(p.server_id, length=p.length) or {}
    text = str(data.get("output", ""))
    return ConsoleOutput(server_id=p.server_id, lines=p.length, output=text)


class Diagnostics(SdkModel):
    state: str | None = None
    driver: str | None = None
    hypervisor: str | None = None
    hypervisor_os: str | None = None
    uptime: int | None = None
    num_cpus: int | None = None
    num_disks: int | None = None
    num_nics: int | None = None
    cpu_details: list[dict[str, Any]] | None = None
    memory_details: dict[str, Any] | None = None
    disk_details: list[dict[str, Any]] | None = None
    nic_details: list[dict[str, Any]] | None = None


def diagnostics(ctx: ExecutionContext, server_id: str) -> Diagnostics:
    _owned_server(ctx, server_id)
    result: Diagnostics = Diagnostics.from_sdk(ctx.conn.compute.get_server_diagnostics(server_id))
    return result


class ComputeQuota(BaseModel):
    project_id: str
    limits: dict[str, Any]
    usage: dict[str, Any] | None = None


def compute_quota(ctx: ExecutionContext, project_id: str) -> ComputeQuota:
    qs = ctx.conn.compute.get_quota_set(project_id, usage=True)
    raw = qs.to_dict(computed=False)
    keys = (
        "cores",
        "instances",
        "ram",
        "key_pairs",
        "server_groups",
        "server_group_members",
        "metadata_items",
    )
    usage = raw.get("usage") or None
    return ComputeQuota(
        project_id=project_id,
        limits={k: raw.get(k) for k in keys if raw.get(k) is not None},
        usage={k: v for k, v in usage.items() if k in keys} if isinstance(usage, dict) else None,
    )


class Usage(SdkModel):
    project_id: str | None = None
    start: str | None = None
    stop: str | None = None
    total_hours: float | None = None
    total_vcpus_usage: float | None = None
    total_memory_mb_usage: float | None = None
    total_local_gb_usage: float | None = None
    server_count: int | None = None


def _naive_utc(value: Any) -> Any:
    if value.tzinfo is None:
        return value
    return value.astimezone(UTC).replace(tzinfo=None)


def project_usage(ctx: ExecutionContext, project_id: str, start: Any, end: Any) -> Usage:
    # Nova parses only offset-free timestamps ("Invalid datetime string" otherwise), and the
    # SDK sends isoformat(): pass naive UTC.
    usage = ctx.conn.compute.get_usage(project_id, start=_naive_utc(start), end=_naive_utc(end))
    model: Usage = Usage.from_sdk(usage)
    model.server_count = len(getattr(usage, "server_usages", None) or [])
    model.project_id = project_id
    return model
