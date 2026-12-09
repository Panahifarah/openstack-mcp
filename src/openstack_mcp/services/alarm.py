"""Aodh (alarm) adapter over declared REST calls: alarms and their history.

Alarm actions (``alarm_actions``, ``ok_actions``, ``insufficient_data_actions``) are webhook URLs
that can embed credentials, and history ``detail`` echoes them, so neither is returned. Rules are
not returned either. Listings are pinned to the call's project explicitly; Aodh already does this
for non-admins and for admins that do not ask for all projects.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, ClassVar, Literal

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
    ensure_owned,
    owned_target,
)

if TYPE_CHECKING:
    from openstack_mcp.core.execution import ExecutionContext

SERVICE = "alarm"

ALARMS = rest.RestCall(SERVICE, "GET", "2", "/alarms", id_key="alarm_id")
ALARM = rest.RestCall(SERVICE, "GET", "2", "/alarms/{alarm_id}", id_key="alarm_id")
DELETE = rest.RestCall(SERVICE, "DELETE", "2", "/alarms/{alarm_id}")
HISTORY = rest.RestCall(SERVICE, "GET", "2", "/alarms/{alarm_id}/history", id_key="event_id")


class Alarm(SdkModel):
    """No actions (webhook URLs) and no rules."""

    sdk_names: ClassVar[dict[str, str]] = {"id": "alarm_id"}
    id: str
    name: str | None = None
    description: str | None = None
    type: str | None = None
    enabled: bool | None = None
    state: str | None = None
    state_reason: str | None = None
    severity: str | None = None
    repeat_actions: bool | None = None
    project_id: str | None = None
    state_timestamp: str | None = None
    timestamp: str | None = None


class AlarmChange(SdkModel):
    """No ``detail``: it repeats the alarm, actions included."""

    sdk_names: ClassVar[dict[str, str]] = {"id": "event_id"}
    id: str
    type: str | None = None
    timestamp: str | None = None
    on_behalf_of: str | None = None
    user_id: str | None = None


class AlarmFilters(Args):
    name: str | None = Field(default=None, max_length=255)
    type: str | None = Field(default=None, max_length=64)
    state: Literal["ok", "alarm", "insufficient data"] | None = None
    severity: Literal["low", "moderate", "critical"] | None = None
    enabled: bool | None = None


def _value(v: Any) -> str:
    return str(v).lower() if isinstance(v, bool) else str(v)


def _list(ctx: ExecutionContext, q: dict[str, Any]) -> Any:
    pairs: list[tuple[str, Any]] = []
    filters = {k: v for k, v in q.items() if k not in ("limit", "marker")}
    if ctx.project_id is not None:
        filters["project_id"] = ctx.project_id
    for key, val in filters.items():  # Aodh allows only "eq", and each field once
        pairs += [("q.field", key), ("q.op", "eq"), ("q.value", _value(val))]
    pairs += [(k, q[k]) for k in ("limit", "marker") if k in q]
    return rest.items(ctx, ALARMS, query=pairs)


def _get(ctx: ExecutionContext, alarm_id: str) -> Any:
    return rest.one(ctx, ALARM, {"alarm_id": alarm_id})


def _history(ctx: ExecutionContext, alarm_id: str) -> Any:
    alarm = _get(ctx, alarm_id)  # history is project-scoped by Aodh; checked here as well
    ensure_owned(ctx, alarm, "project_id", "alarm")
    return rest.items(ctx, HISTORY, {"alarm_id": alarm_id})


REGISTRY.resource(
    ResourceDescriptor(
        SERVICE,
        "alarm",
        "Telemetry alarms of the project (no actions or rules).",
        Alarm,
        list_fn=lambda ctx, q, p: _list(ctx, q),
        get_fn=lambda ctx, i, p: _get(ctx, i),
        filters=AlarmFilters,
        marker_supported=True,
        owner_attr="project_id",
        declared_list=ALARMS,
    )
)
REGISTRY.resource(
    ResourceDescriptor(
        SERVICE,
        "alarm_history",
        "State and rule changes of one alarm (no change details).",
        AlarmChange,
        list_fn=lambda ctx, q, p: _history(ctx, p or ""),
        parent="alarm_id",
        declared_list=HISTORY,
    )
)


class AlarmRef(Args):
    alarm_id: Uuid


def _delete(ctx: ExecutionContext, p: AlarmRef) -> ActionResult:
    rest.request(ctx, DELETE, {"alarm_id": p.alarm_id})
    return ActionResult(
        operation="alarm.alarm.delete",
        resource_type="alarm.alarm",
        resource_id=p.alarm_id,
        state="deleted",
        final=True,
    )


REGISTRY.operation(
    OperationDescriptor(
        SERVICE,
        "alarm",
        "delete",
        "Delete alarm",
        "Deletes an Aodh alarm. Anything it drives (autoscaling, notifications) stops.",
        Risk.HIGH,
        AlarmRef,
        _delete,
        target=owned_target("alarm.alarm", _get, "alarm_id"),
        consequences=(
            "Actions the alarm triggers, such as Heat autoscaling or notifications, stop.",
            "Its history is no longer reachable.",
        ),
        declared_rest=True,
    )
)
