"""Heat (orchestration) adapter.

Heat lists only the token's project. Stack parameters, environments, files, templates and outputs
are never returned: they often carry passwords and keys. Stacks are created only from an inline
template: ``template_url`` and URL resource types would make Heat fetch arbitrary URLs.
"""

from __future__ import annotations

from collections import Counter
from functools import cache
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any, Literal

import yaml
from pydantic import Field, field_validator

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
    ensure_owned,
    poll,
    wait_seconds,
)

if TYPE_CHECKING:
    from openstack.orchestration.v1._proxy import Proxy as HeatProxy

    from openstack_mcp.core.execution import ExecutionContext
    from openstack_mcp.tools.spec import Target

SERVICE = "orchestration"
MAX_TEMPLATE_BYTES = 512 * 1024


def _heat(ctx: ExecutionContext) -> HeatProxy:
    return ctx.conn.orchestration


class Stack(SdkModel):
    id: str
    name: str | None = None
    status: str | None = None
    status_reason: str | None = None
    description: str | None = None
    parent_id: str | None = None
    timeout_mins: int | None = None
    is_rollback_disabled: bool | None = None
    tags: list[str] | None = None
    created_at: str | None = None
    updated_at: str | None = None


class StackResource(SdkModel):
    name: str | None = None
    resource_type: str | None = None
    physical_resource_id: str | None = None
    status: str | None = None
    status_reason: str | None = None
    required_by: list[str] = Field(default_factory=list)
    updated_at: str | None = None


class StackEvent(SdkModel):
    id: str
    resource_name: str | None = None
    physical_resource_id: str | None = None
    resource_status: str | None = None
    resource_status_reason: str | None = None
    event_time: str | None = None


class StackFilters(Args):
    name: str | None = Field(default=None, max_length=255)
    status: str | None = Field(default=None, max_length=32, description="e.g. CREATE_FAILED")


class EventFilters(Args):
    resource_name: str | None = Field(default=None, max_length=255)
    resource_status: str | None = Field(default=None, max_length=32)
    sort_dir: Literal["asc", "desc"] | None = None


def _stack(ctx: ExecutionContext, ident: str) -> Any:
    # Proxy.get_stack(resolve_outputs=False) does not reach Stack.fetch in openstacksdk 4.26.0,
    # so Heat would resolve every output (slow, and calls other services). Fetch directly.
    from openstack.orchestration.v1.stack import Stack as SdkStack

    return SdkStack.existing(id=ident).fetch(_heat(ctx), resolve_outputs=False)


# Heat does not scope admins: GET /stacks/{id} returns other projects' stacks to an admin, and the
# stack list (without global_tenant) is not filtered by project for an admin either (heat
# engine/service.py _get_stack, db/api.py _query_stack_get_all). Neither response has a plain
# owner field for the SDK, so ownership comes from:
# - show: the built-in parameter OS::project_id, which Heat derives from the stored stack tenant
#   (engine/stack.py Stack.__init__ and identifier(); hot/parameters.py), not from the caller;
# - list: the "project" key Heat adds to rows for admin callers only (views/stacks_view.py,
#   include_project=cnxt.is_admin). Non-admin lists are already scoped and carry no such key.
OWNER_PARAMETER = "OS::project_id"


def _owned_stack(ctx: ExecutionContext, ident: str) -> Any:
    stack = _stack(ctx, ident)
    owner = (stack.parameters or {}).get(OWNER_PARAMETER)
    ensure_owned(ctx, SimpleNamespace(project_id=owner), "project_id", "stack")
    return stack


@cache
def _listed_stack_type() -> Any:
    from openstack import resource
    from openstack.orchestration.v1.stack import Stack as SdkStack

    class ListedStack(SdkStack):
        #: Owning project; present in list rows for admin callers only.
        project = resource.Body("project")

    return ListedStack


def _list_stacks(ctx: ExecutionContext, query: dict[str, Any]) -> Any:
    # Proxy.stacks() is _list(Stack, **query); the subclass only adds the "project" key.
    for stack in _heat(ctx)._list(_listed_stack_type(), **query):
        if ctx.project_id is None or stack.project in (None, ctx.project_id):
            yield stack


REGISTRY.resource(
    ResourceDescriptor(
        SERVICE,
        "stack",
        "Heat stacks of the project (no parameters, templates or outputs).",
        Stack,
        list_fn=lambda ctx, q, p: _list_stacks(ctx, q),
        get_fn=lambda ctx, i, p: _owned_stack(ctx, i),
        filters=StackFilters,
        marker_supported=True,
    )
)
REGISTRY.resource(
    ResourceDescriptor(
        SERVICE,
        "stack_resource",
        "Resources of one stack, with their physical IDs and status.",
        StackResource,
        list_fn=lambda ctx, q, p: _heat(ctx).resources(_owned_stack(ctx, p or ""), **q),
        parent="stack_id",
    )
)
REGISTRY.resource(
    ResourceDescriptor(
        SERVICE,
        "stack_event",
        "Events of one stack: what happened to which resource, and why it failed.",
        StackEvent,
        list_fn=lambda ctx, q, p: _heat(ctx).stack_events(_owned_stack(ctx, p or ""), **q),
        filters=EventFilters,
        parent="stack_id",
    )
)


# --------------------------------------------------------------------------- operations


class StackRef(Args):
    stack_id: Uuid


def _stack_target(ctx: ExecutionContext, p: Any) -> Target:
    from openstack_mcp.tools.spec import Target

    stack = _owned_stack(ctx, p.stack_id)
    return Target(type="orchestration.stack", id=stack.id, name=stack.name)


def _stack_deps(ctx: ExecutionContext, p: StackRef) -> list[str]:
    stack = _stack(ctx, p.stack_id)
    resources = list(_heat(ctx).resources(stack))
    kinds = Counter(r.resource_type for r in resources)
    deps = [f"status: {stack.status}"]
    deps += [f"{n} x {kind}" for kind, n in kinds.most_common(20)]
    if len(kinds) > 20:
        deps.append(f"... and {len(kinds) - 20} more resource type(s)")
    return deps


def _result(op: str, stack: Any, state: str | None, final: bool) -> ActionResult:
    return ActionResult(
        operation=op,
        resource_type="orchestration.stack",
        resource_id=stack.id,
        resource_name=stack.name,
        state=state,
        final=final,
    )


def _wait_status(
    ctx: ExecutionContext, op: str, stack_id: str, wait: bool, action: str
) -> ActionResult:
    stack = _stack(ctx, stack_id)
    final = stack.status == f"{action}_COMPLETE"
    if wait and not final:
        stack, final = poll(
            lambda: _stack(ctx, stack_id),
            lambda s: s.status == f"{action}_COMPLETE",
            lambda s: str(s.status).endswith("_FAILED"),
            wait_seconds(ctx),
        )
        if str(stack.status).endswith("_FAILED"):
            raise ToolError(
                ErrorCategory.CONFLICT,
                f"The stack went to {stack.status}: {stack.status_reason}",
                details={"stack_id": stack_id},
            )
        if not final:
            ctx.warn("Timed out waiting; the stack is still in progress.")
    if not final:
        ctx.accepted()
    return _result(op, stack, stack.status, final)


class CreateStackArgs(Args):
    name: str = Field(max_length=255, pattern=r"^[A-Za-z][A-Za-z0-9_.-]*$")
    template: str = Field(
        max_length=MAX_TEMPLATE_BYTES,
        description="HOT template as YAML or JSON text. No get_file or URL resource types.",
    )
    parameters: dict[str, str | int | float | bool] = Field(default_factory=dict, max_length=100)
    timeout_mins: int | None = Field(default=None, ge=1, le=1440)
    rollback_on_failure: bool = Field(
        default=False, description="Delete what was created if the stack fails."
    )
    wait: bool = Field(default=False, description="Poll until CREATE_COMPLETE or failure.")

    @field_validator("template")
    @classmethod
    def _template(cls, v: str) -> str:
        parse_template(v)
        return v


class _HeatLoader(yaml.SafeLoader):
    """Safe YAML without timestamps, like Heat's own loader.

    Plain safe_load turns ``heat_template_version: 2021-04-16`` into a date, which is not JSON.
    """


_HeatLoader.yaml_implicit_resolvers = {
    key: [r for r in resolvers if r[0] != "tag:yaml.org,2002:timestamp"]
    for key, resolvers in yaml.SafeLoader.yaml_implicit_resolvers.items()
}


def parse_template(text: str) -> dict[str, Any]:
    """Parse and screen a template. Refuses features that make Heat read files or URLs."""
    try:
        data = yaml.load(text, Loader=_HeatLoader)  # noqa: S506  # SafeLoader subclass
    except yaml.YAMLError as exc:
        raise ValueError(f"the template is not valid YAML or JSON: {exc}") from None
    if not isinstance(data, dict) or "heat_template_version" not in data:
        raise ValueError("the template needs heat_template_version")
    resources = data.get("resources") or {}
    if not isinstance(resources, dict):
        raise ValueError("resources must be a mapping")
    for name, res in resources.items():
        kind = str((res or {}).get("type", "")) if isinstance(res, dict) else ""
        if "://" in kind or kind.endswith((".yaml", ".yml", ".template")):
            raise ValueError(f"resource {name}: nested template files and URLs are not supported")
        if kind == "OS::Glance::WebImage":
            # Glance downloads from its location: the URL import that policy.allow_url_import
            # gates for image.image.import_from_url.
            raise ValueError(
                f"resource {name}: OS::Glance::WebImage is not supported; Glance would fetch its "
                "URL (use image.image.import_from_url)"
            )
        props = res.get("properties") if isinstance(res, dict) else None
        if kind == "OS::Heat::Stack" and isinstance(props, dict) and props.get("context"):
            # region_name, credential_secret_id (another cloud) or insecure (no TLS checks).
            raise ValueError(
                f"resource {name}: OS::Heat::Stack context is not supported; nested stacks stay "
                "in the call's region and project"
            )

    def walk(node: Any) -> None:
        if isinstance(node, dict):
            if "get_file" in node:
                raise ValueError("get_file is not supported: the server sends no files")
            for child in node.values():
                walk(child)
        elif isinstance(node, list):
            for child in node:
                walk(child)

    walk(data)
    return data


def _create_deps(ctx: ExecutionContext, p: CreateStackArgs) -> list[str]:
    template = parse_template(p.template)
    _heat(ctx).validate_template(template)  # raises on an invalid template
    kinds = Counter(str(r.get("type")) for r in (template.get("resources") or {}).values() if r)
    deps = ["Heat validated the template"]
    deps += [f"creates {n} x {kind}" for kind, n in kinds.most_common()]
    return deps


def _create_target(ctx: ExecutionContext, p: CreateStackArgs) -> Target:
    from openstack_mcp.tools.spec import Target

    return Target(type="orchestration.stack (new)", id=p.name, name=p.name)


def _create_stack(ctx: ExecutionContext, p: CreateStackArgs) -> ActionResult:
    stack = _heat(ctx).create_stack(
        name=p.name,
        template=parse_template(p.template),
        parameters=p.parameters,
        timeout_mins=p.timeout_mins,
        disable_rollback=not p.rollback_on_failure,
    )
    ctx.targets.append(stack.id)
    return _wait_status(ctx, "orchestration.stack.create", stack.id, p.wait, "CREATE")


class DeleteStackArgs(StackRef):
    wait: bool = Field(default=False, description="Poll until it is deleted or fails.")


def _delete_stack(ctx: ExecutionContext, p: DeleteStackArgs) -> ActionResult:
    from openstack import exceptions

    stack = _stack(ctx, p.stack_id)
    _heat(ctx).delete_stack(stack, ignore_missing=False)
    final, state = False, "DELETE_IN_PROGRESS"
    if p.wait:

        def fetch() -> Any:
            try:
                return _stack(ctx, p.stack_id)
            except exceptions.NotFoundException:
                return None

        last, final = poll(
            fetch,
            lambda s: s is None or s.status == "DELETE_COMPLETE",
            lambda s: s is not None and s.status == "DELETE_FAILED",
            wait_seconds(ctx),
        )
        if last is not None and last.status == "DELETE_FAILED":
            raise ToolError(
                ErrorCategory.CONFLICT,
                f"The stack went to DELETE_FAILED: {last.status_reason}",
                details={"stack_id": p.stack_id},
            )
        state = "DELETE_COMPLETE" if final else (last.status if last else state)
        if not final:
            ctx.warn("Timed out waiting; the deletion is still in progress.")
    if not final:
        ctx.accepted()
    return _result("orchestration.stack.delete", stack, state, final)


def _stack_action(op: str, method: str, action: str) -> Any:
    def run(ctx: ExecutionContext, p: StackRef) -> ActionResult:
        stack = _stack(ctx, p.stack_id)
        getattr(_heat(ctx), method)(stack)
        return _wait_status(ctx, op, p.stack_id, False, action)

    return run


REGISTRY.operation(
    OperationDescriptor(
        SERVICE,
        "stack",
        "create",
        "Create stack",
        "Creates a stack from an inline HOT template. The preview validates it with Heat.",
        Risk.HIGH,
        CreateStackArgs,
        _create_stack,
        target=_create_target,
        dependencies=_create_deps,
        consequences=(
            "Creates every resource in the template with this project's credentials and quota.",
        ),
    )
)
REGISTRY.operation(
    OperationDescriptor(
        SERVICE,
        "stack",
        "delete",
        "Delete stack",
        "Deletes a stack and every resource it created.",
        Risk.HIGH,
        DeleteStackArgs,
        _delete_stack,
        target=_stack_target,
        dependencies=_stack_deps,
        consequences=(
            "Every resource of the stack is deleted, including servers, volumes and their data, "
            "unless the template retains them.",
        ),
    )
)
REGISTRY.operation(
    OperationDescriptor(
        SERVICE,
        "stack",
        "suspend",
        "Suspend stack",
        "Suspends the stack's resources (for example, servers are suspended).",
        Risk.MEDIUM,
        StackRef,
        _stack_action("orchestration.stack.suspend", "suspend_stack", "SUSPEND"),
        target=_stack_target,
        consequences=("Services in the stack become unavailable until it is resumed.",),
    )
)
REGISTRY.operation(
    OperationDescriptor(
        SERVICE,
        "stack",
        "resume",
        "Resume stack",
        "Resumes a suspended stack.",
        Risk.LOW,
        StackRef,
        _stack_action("orchestration.stack.resume", "resume_stack", "RESUME"),
        target=_stack_target,
    )
)
REGISTRY.operation(
    OperationDescriptor(
        SERVICE,
        "stack",
        "check",
        "Check stack",
        "Asks Heat to compare the stack's resources with the real ones; see stack events.",
        Risk.LOW,
        StackRef,
        _stack_action("orchestration.stack.check", "check_stack", "CHECK"),
        target=_stack_target,
    )
)
