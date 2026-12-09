"""Blazar (reservation) adapter over declared REST calls: leases and reservable hosts.

Trust IDs, lease events and host CPU details are not returned. Blazar shows an admin every
project's leases and documents no filters, so lease listings are filtered to the call's project
here.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from pydantic import Field

from openstack_mcp.security.policy import Risk
from openstack_mcp.services import rest
from openstack_mcp.services.base import (
    REGISTRY,
    ActionResult,
    Args,
    OperationDescriptor,
    ResourceDescriptor,
    SdkModel,
    Uuid,
    owned_target,
)

if TYPE_CHECKING:
    from openstack_mcp.core.execution import ExecutionContext

SERVICE = "reservation"
MICROVERSION = "reservation 1.0"


def _call(method: rest.Method, path: str, key: str | None = None) -> rest.RestCall:
    return rest.RestCall(SERVICE, method, "1", path, key, microversion=MICROVERSION)


LEASES = _call("GET", "/leases", "leases")
LEASE = _call("GET", "/leases/{lease_id}", "lease")
DELETE = _call("DELETE", "/leases/{lease_id}")
HOSTS = _call("GET", "/os-hosts", "hosts")
HOST = _call("GET", "/os-hosts/{host_id}", "host")


class Reservation(SdkModel):
    id: str
    resource_type: str | None = None
    status: str | None = None


class Lease(SdkModel):
    """No ``trust_id`` or events."""

    id: str
    name: str | None = None
    status: str | None = None
    degraded: bool | None = None
    start_date: str | None = None
    end_date: str | None = None
    project_id: str | None = None
    reservations: list[Reservation] = Field(default_factory=list)


class ReservableHost(SdkModel):
    """No ``trust_id``, ``cpu_info`` or extra capabilities."""

    id: str
    hypervisor_hostname: str | None = None
    hypervisor_type: str | None = None
    vcpus: int | None = None
    memory_mb: int | None = None
    local_gb: int | None = None
    reservable: bool | None = None
    status: str | None = None


def _get(ctx: ExecutionContext, lease_id: str) -> Any:
    return rest.one(ctx, LEASE, {"lease_id": lease_id})


def _leases(ctx: ExecutionContext) -> Any:
    own = ctx.project_id
    return (
        lease
        for lease in rest.items(ctx, LEASES)
        if own is None or getattr(lease, "project_id", None) == own
    )


REGISTRY.resource(
    ResourceDescriptor(
        SERVICE,
        "lease",
        "Leases of the project with their reservations.",
        Lease,
        list_fn=lambda ctx, q, p: _leases(ctx),
        get_fn=lambda ctx, i, p: _get(ctx, i),
        owner_attr="project_id",
        declared_list=LEASES,
    )
)
REGISTRY.resource(
    ResourceDescriptor(
        SERVICE,
        "host",
        "Compute hosts enrolled in Blazar for reservation.",
        ReservableHost,
        list_fn=lambda ctx, q, p: rest.items(ctx, HOSTS),
        get_fn=lambda ctx, i, p: rest.one(ctx, HOST, {"host_id": i}),
        typical_role="admin",
        declared_list=HOSTS,
    )
)


class LeaseRef(Args):
    lease_id: Uuid


def _deps(ctx: ExecutionContext, p: LeaseRef) -> list[str]:
    lease = _get(ctx, p.lease_id)
    notes = [f"status: {getattr(lease, 'status', None)}"]
    if getattr(lease, "status", None) == "ACTIVE":
        notes.append("WARNING: the lease is active; instances and hosts it reserved are released.")
    return notes


def _delete(ctx: ExecutionContext, p: LeaseRef) -> ActionResult:
    rest.request(ctx, DELETE, {"lease_id": p.lease_id})
    return ActionResult(
        operation="reservation.lease.delete",
        resource_type="reservation.lease",
        resource_id=p.lease_id,
        state="deleting",
        final=False,
    )


REGISTRY.operation(
    OperationDescriptor(
        SERVICE,
        "lease",
        "delete",
        "Delete lease",
        "Deletes a lease and ends its reservations.",
        Risk.HIGH,
        LeaseRef,
        _delete,
        target=owned_target("reservation.lease", _get, "lease_id"),
        dependencies=_deps,
        consequences=(
            "Reserved capacity is released; instances on reserved hosts may be deleted.",
        ),
        declared_rest=True,
    )
)
