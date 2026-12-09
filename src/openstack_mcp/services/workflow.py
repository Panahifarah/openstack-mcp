"""Mistral (workflow) adapter: read-only workflows, executions and cron triggers.

Workflow definitions, execution inputs, outputs and parameters, and cron trigger inputs are never
returned: they often carry credentials passed between tasks.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from pydantic import Field

from openstack_mcp.services.base import REGISTRY, Args, ResourceDescriptor, SdkModel

if TYPE_CHECKING:
    from openstack.workflow.v2._proxy import Proxy as MistralProxy

    from openstack_mcp.core.execution import ExecutionContext

SERVICE = "workflow"


def _mistral(ctx: ExecutionContext) -> MistralProxy:
    return ctx.conn.workflow


class Workflow(SdkModel):
    id: str
    name: str | None = None
    scope: str | None = None
    tags: list[str] | None = None
    project_id: str | None = None
    created_at: str | None = None


class Execution(SdkModel):
    """No ``input``, ``output`` or ``params``."""

    id: str
    workflow_name: str | None = None
    workflow_id: str | None = None
    description: str | None = None
    status: str | None = None
    status_info: str | None = None
    created_at: str | None = None
    updated_at: str | None = None


class CronTrigger(SdkModel):
    """No ``workflow_input`` or ``workflow_params``."""

    id: str
    name: str | None = None
    workflow_name: str | None = None
    pattern: str | None = None
    next_execution_time: str | None = None
    remaining_executions: int | None = None
    project_id: str | None = None


class CronFilters(Args):
    name: str | None = Field(default=None, max_length=255)
    workflow_name: str | None = Field(default=None, max_length=255)


REGISTRY.resource(
    ResourceDescriptor(
        SERVICE,
        "workflow",
        "Workflow definitions (names and tags only).",
        Workflow,
        list_fn=lambda ctx, q, p: _mistral(ctx).workflows(**q),
        get_fn=lambda ctx, i, p: _mistral(ctx).get_workflow(i),
        marker_supported=True,
        owner_attr="project_id",
    )
)
REGISTRY.resource(
    ResourceDescriptor(
        SERVICE,
        "execution",
        "Workflow executions with status and error information (no inputs or outputs).",
        Execution,
        list_fn=lambda ctx, q, p: _mistral(ctx).executions(**q),
        get_fn=lambda ctx, i, p: _mistral(ctx).get_execution(i),
        marker_supported=True,
    )
)
REGISTRY.resource(
    ResourceDescriptor(
        SERVICE,
        "cron_trigger",
        "Scheduled workflow triggers of the project.",
        CronTrigger,
        list_fn=lambda ctx, q, p: _mistral(ctx).cron_triggers(**q),
        get_fn=lambda ctx, i, p: _mistral(ctx).get_cron_trigger(i),
        filters=CronFilters,
        marker_supported=True,
        owner_attr="project_id",
    )
)
