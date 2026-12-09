"""Watcher (resource optimization) adapter over declared REST calls. Admin only by default policy.

Read audits, audit templates, action plans, actions, goals and strategies; cancel an action plan.
Efficacy details, scopes and links are not returned.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, ClassVar

from pydantic import Field

from openstack_mcp.core.errors import ErrorCategory, ToolError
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
)

if TYPE_CHECKING:
    from openstack_mcp.core.execution import ExecutionContext
    from openstack_mcp.tools.spec import Target

SERVICE = "resource-optimization"
MICROVERSION = "infra-optim 1.0"


def _call(method: rest.Method, path: str, key: str | None = None) -> rest.RestCall:
    return rest.RestCall(SERVICE, method, "1", path, key, microversion=MICROVERSION, id_key="uuid")


class _Uuid(SdkModel):
    sdk_names: ClassVar[dict[str, str]] = {"id": "uuid"}
    id: str


class Audit(_Uuid):
    name: str | None = None
    audit_type: str | None = None
    state: str | None = None
    goal_name: str | None = None
    strategy_name: str | None = None
    interval: str | int | None = None
    next_run_time: str | None = None
    auto_trigger: bool | None = None


class AuditTemplate(_Uuid):
    name: str | None = None
    goal_name: str | None = None
    strategy_name: str | None = None


class ActionPlan(_Uuid):
    state: str | None = None
    audit_uuid: str | None = None
    strategy_name: str | None = None


class Action(_Uuid):
    action_type: str | None = None
    state: str | None = None
    action_plan_uuid: str | None = None
    parents: list[str] | None = None


class Goal(_Uuid):
    name: str | None = None
    display_name: str | None = None


class Strategy(_Uuid):
    name: str | None = None
    display_name: str | None = None
    goal_name: str | None = None


class GoalStrategyFilters(Args):
    goal: str | None = Field(default=None, max_length=255, description="Goal UUID or name.")
    strategy: str | None = Field(default=None, max_length=255, description="Strategy UUID or name.")


class ActionPlanFilters(Args):
    audit_uuid: Uuid | None = None
    strategy: str | None = Field(default=None, max_length=255)


class ActionFilters(Args):
    action_plan_uuid: Uuid | None = None
    audit_uuid: Uuid | None = None


class GoalFilter(Args):
    goal: str | None = Field(default=None, max_length=255)


def _register(
    name: str, plural: str, desc: str, model: type[SdkModel], filters: type[Args], marker: bool
) -> None:
    listing = _call("GET", f"/{plural}", plural)
    single = _call("GET", f"/{plural}/{{ident}}")
    REGISTRY.resource(
        ResourceDescriptor(
            SERVICE,
            name,
            desc,
            model,
            list_fn=lambda ctx, q, p: rest.items(ctx, listing, query=q),
            get_fn=lambda ctx, i, p: rest.one(ctx, single, {"ident": i}),
            filters=filters,
            marker_supported=marker,
            typical_role="admin",
            declared_list=listing,
        )
    )


_register(
    "audit", "audits", "Optimization audits and their state.", Audit, GoalStrategyFilters, True
)
_register(
    "audit_template",
    "audit_templates",
    "Audit templates (goal and strategy).",
    AuditTemplate,
    GoalStrategyFilters,
    True,
)
_register(
    "action_plan",
    "action_plans",
    "Action plans produced by audits.",
    ActionPlan,
    ActionPlanFilters,
    True,
)
_register(
    "action",
    "actions",
    "Actions of action plans (migrations, state changes).",
    Action,
    ActionFilters,
    True,
)
_register("goal", "goals", "Optimization goals.", Goal, Args, False)
_register("strategy", "strategies", "Strategies that reach goals.", Strategy, GoalFilter, False)

PLAN = _call("GET", "/action_plans/{plan_id}")
PATCH_PLAN = _call("PATCH", "/action_plans/{plan_id}")
CANCELLABLE = {"RECOMMENDED": "CANCELLED", "PENDING": "CANCELLED", "ONGOING": "CANCELLING"}


class PlanRef(Args):
    action_plan_id: Uuid


def _plan(ctx: ExecutionContext, p: PlanRef) -> Any:
    return rest.one(ctx, PLAN, {"plan_id": p.action_plan_id})


def _target(ctx: ExecutionContext, p: PlanRef) -> Target:
    from openstack_mcp.tools.spec import Target

    return Target(type="resource-optimization.action_plan", id=p.action_plan_id)


def _deps(ctx: ExecutionContext, p: PlanRef) -> list[str]:
    state = getattr(_plan(ctx, p), "state", None)
    notes = [f"state: {state}"]
    if state == "ONGOING":
        notes.append("WARNING: the plan is running; actions already done are not rolled back.")
    elif state not in CANCELLABLE:
        notes.append(f"WARNING: a plan in state {state} cannot be cancelled.")
    return notes


def _cancel(ctx: ExecutionContext, p: PlanRef) -> ActionResult:
    state = getattr(_plan(ctx, p), "state", None)
    new = CANCELLABLE.get(str(state))
    if new is None:
        raise ToolError(
            ErrorCategory.CONFLICT, f"Action plan is {state}; only {sorted(CANCELLABLE)} cancel."
        )
    body = [{"op": "replace", "path": "/state", "value": new}]
    plan = rest.request(ctx, PATCH_PLAN, {"plan_id": p.action_plan_id}, body=body)
    return ActionResult(
        operation="resource-optimization.action_plan.cancel",
        resource_type="resource-optimization.action_plan",
        resource_id=p.action_plan_id,
        state=(plan or {}).get("state", new) if isinstance(plan, dict) else new,
        final=new == "CANCELLED",
    )


REGISTRY.operation(
    OperationDescriptor(
        SERVICE,
        "action_plan",
        "cancel",
        "Cancel action plan",
        "Cancels a recommended, pending or running action plan. Done actions are not undone.",
        Risk.MEDIUM,
        PlanRef,
        _cancel,
        target=_target,
        dependencies=_deps,
        consequences=("Remaining actions of the plan do not run.",),
        typical_role="admin",
        declared_rest=True,
    )
)
