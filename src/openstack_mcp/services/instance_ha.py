"""Masakari (instance HA) adapter: failover segments, hosts and notifications. Admin only.

Notification payloads are not returned. The only change offered is a host's maintenance flag.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import TYPE_CHECKING, ClassVar

from pydantic import Field

from openstack_mcp.security.policy import Risk
from openstack_mcp.services.base import (
    REGISTRY,
    ActionResult,
    Args,
    OperationDescriptor,
    ResourceDescriptor,
    SdkModel,
    Uuid,
)

if TYPE_CHECKING:
    from openstack.instance_ha.v1._proxy import Proxy as MasakariProxy

    from openstack_mcp.core.execution import ExecutionContext
    from openstack_mcp.tools.spec import Target

SERVICE = "instance-ha"
# No server-side markers: openstacksdk pages with the integer ``id`` while Masakari's API
# addresses objects by UUID; listings are capped locally instead.


def _masakari(ctx: ExecutionContext) -> MasakariProxy:
    return ctx.conn.instance_ha


# Masakari's ``id`` is an internal integer; the API addresses objects by UUID.
class Segment(SdkModel):
    sdk_names: ClassVar[dict[str, str]] = {"id": "uuid"}
    id: str
    name: str | None = None
    description: str | None = None
    recovery_method: str | None = None
    service_type: str | None = None
    is_enabled: bool | None = None


class HaHost(SdkModel):
    sdk_names: ClassVar[dict[str, str]] = {"id": "uuid"}
    id: str
    name: str | None = None
    type: str | None = None
    control_attributes: str | None = None
    on_maintenance: bool | None = None
    reserved: bool | None = None
    failover_segment_id: str | None = None


class Notification(SdkModel):
    """No ``payload``."""

    sdk_names: ClassVar[dict[str, str]] = {"id": "notification_uuid"}
    id: str
    type: str | None = None
    status: str | None = None
    hostname: str | None = None
    source_host_uuid: str | None = None
    generated_time: str | None = None


class SegmentFilters(Args):
    recovery_method: str | None = Field(default=None, max_length=32)
    is_enabled: bool | None = None


class HostFilters(Args):
    on_maintenance: bool | None = None
    reserved: bool | None = None


class NotificationFilters(Args):
    status: str | None = Field(default=None, max_length=32)
    type: str | None = Field(default=None, max_length=32)


REGISTRY.resource(
    ResourceDescriptor(
        SERVICE,
        "segment",
        "Failover segments.",
        Segment,
        list_fn=lambda ctx, q, p: _masakari(ctx).segments(**q),
        get_fn=lambda ctx, i, p: _masakari(ctx).get_segment(i),
        filters=SegmentFilters,
        typical_role="admin",
    )
)
REGISTRY.resource(
    ResourceDescriptor(
        SERVICE,
        "host",
        "Hosts of one failover segment.",
        HaHost,
        list_fn=lambda ctx, q, p: _masakari(ctx).hosts(p or "", **q),
        get_fn=lambda ctx, i, p: _masakari(ctx).get_host(i, p),
        filters=HostFilters,
        parent="segment_id",
        typical_role="admin",
    )
)
REGISTRY.resource(
    ResourceDescriptor(
        SERVICE,
        "notification",
        "Host, process and instance failure notifications and their recovery status.",
        Notification,
        list_fn=lambda ctx, q, p: _masakari(ctx).notifications(**q),
        get_fn=lambda ctx, i, p: _masakari(ctx).get_notification(i),
        filters=NotificationFilters,
        typical_role="admin",
    )
)


class HostRef(Args):
    segment_id: Uuid
    host_id: Uuid


def _target(ctx: ExecutionContext, p: HostRef) -> Target:
    from openstack_mcp.tools.spec import Target

    host = _masakari(ctx).get_host(p.host_id, p.segment_id)
    return Target(type="instance-ha.host", id=host.id, name=host.name or None)


def _set(value: bool) -> Callable[[ExecutionContext, HostRef], ActionResult]:
    def run(ctx: ExecutionContext, p: HostRef) -> ActionResult:
        host = _masakari(ctx).update_host(p.host_id, p.segment_id, on_maintenance=value)
        return ActionResult(
            operation=f"instance-ha.host.{'set' if value else 'unset'}_maintenance",
            resource_type="instance-ha.host",
            resource_id=p.host_id,
            resource_name=host.name,
            state="maintenance" if value else "active",
            final=True,
        )

    return run


REGISTRY.operation(
    OperationDescriptor(
        SERVICE,
        "host",
        "set_maintenance",
        "Set HA host maintenance",
        "Marks a host as under maintenance: Masakari ignores its failures.",
        Risk.MEDIUM,
        HostRef,
        _set(True),
        target=_target,
        consequences=("Failures of this host are no longer recovered automatically.",),
        typical_role="admin",
    )
)
REGISTRY.operation(
    OperationDescriptor(
        SERVICE,
        "host",
        "unset_maintenance",
        "Unset HA host maintenance",
        "Takes a host out of maintenance so Masakari recovers its failures again.",
        Risk.MEDIUM,
        HostRef,
        _set(False),
        target=_target,
        consequences=("Masakari acts on this host's failures again.",),
        typical_role="admin",
    )
)
