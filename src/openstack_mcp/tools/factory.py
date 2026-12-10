"""Build ToolSpecs from service descriptors.

High-level tools (``list_servers``, ``delete_server``) and the generic tools
(``list_resources``, ``execute_service_operation``) share these factories, so a resource or
operation behaves identically whichever tool reaches it.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import Any, Literal, cast

from pydantic import BaseModel, Field, create_model

from openstack_mcp.core.errors import ErrorCategory, ToolError
from openstack_mcp.core.execution import ExecutionContext
from openstack_mcp.core.pagination import Page, make_page
from openstack_mcp.core.scope import ScopeArgs
from openstack_mcp.security.policy import Risk
from openstack_mcp.services.base import (
    ActionResult,
    NameOrId,
    OperationDescriptor,
    ResourceDescriptor,
    ResourceId,
    ensure_owned,
    validate_params,
)
from openstack_mcp.tools.spec import ConfirmArgs, DryRunArgs, Preview, ToolSpec

SERVICE_TOOLSETS: dict[str, str] = {
    "identity": "identity",
    "compute": "compute",
    "network": "network",
    "image": "image",
    "block-storage": "block_storage",
    "placement": "placement",
    "load-balancer": "load_balancer",
    "dns": "dns",
    "orchestration": "orchestration",
    "object-store": "object_store",
    "key-manager": "key_manager",
    "shared-file-system": "shared_file_system",
    "baremetal": "baremetal",
    "container-infrastructure-management": "container_infra",
    "database": "database",
    "instance-ha": "instance_ha",
    "accelerator": "accelerator",
    "workflow": "workflow",
    "message": "message",
    "alarm": "alarm",
    "resource-optimization": "resource_optimization",
    "rating": "rating",
    "application-container": "application_container",
    "reservation": "reservation",
}


def literal(values: list[str]) -> Any:
    """A ``Literal[...]`` type over runtime values (rendered as a JSON Schema enum)."""
    if not values:
        raise ValueError("an enum needs at least one value")
    return Literal[tuple(values)]  # runtime-built enum


def service_enabled(service_type: str, toolsets: frozenset[str] | None) -> bool:
    return toolsets is None or SERVICE_TOOLSETS.get(service_type, "") in toolsets


# --------------------------------------------------------------------------- reading


class ListControls(BaseModel):
    limit: int | None = Field(default=None, ge=1, description="Maximum items to return.")
    marker: ResourceId | None = Field(
        default=None, description="`next_marker` of the previous page."
    )


def _check_parent(desc: ResourceDescriptor, parent_id: str | None) -> None:
    if desc.parent and not parent_id:
        raise ToolError(
            ErrorCategory.INVALID_ARGUMENT, f"{desc.key} needs {desc.parent} (as parent_id)."
        )
    if not desc.parent and parent_id:
        raise ToolError(ErrorCategory.INVALID_ARGUMENT, f"{desc.key} takes no parent_id.")


def list_page(
    ctx: ExecutionContext,
    desc: ResourceDescriptor,
    filters: BaseModel,
    limit: int | None,
    marker: str | None,
    parent_id: str | None,
    convert: Callable[[Any], Any],
) -> Page[Any]:
    _check_parent(desc, parent_id)
    query = filters.model_dump(exclude_none=True)
    size = ctx.list_limit(limit)
    if desc.marker_supported:
        query["limit"] = size + 1  # page size: one request answers "are there more?"
        if marker:
            query["marker"] = marker
    elif marker:
        raise ToolError(
            ErrorCategory.INVALID_ARGUMENT,
            f"{desc.key} does not support markers; narrow the filters instead.",
        )
    source = desc.list_fn(ctx, query, parent_id)
    if desc.owner_attr is not None and ctx.project_id is not None:
        source = _own_rows(ctx, desc, source)
    return make_page(
        source,
        size,
        convert,
        marker_supported=desc.marker_supported,
        marker_of=lambda o: getattr(o, "id", None) or getattr(o, "name", None),
    )


def _own_rows(ctx: ExecutionContext, desc: ResourceDescriptor, rows: Any) -> Any:
    """Drop rows owned by another project, as fetch_one refuses them.

    Several services list every project's resources to an admin credential unless asked not
    to (Heat, Aodh, Magnum, ...). Rows without an owner value are kept, like in ensure_owned.
    """
    attr = cast(str, desc.owner_attr)
    warned = False
    for row in rows:
        owner = getattr(row, attr, None)
        if owner is None or owner == ctx.project_id:
            yield row
        elif not warned:
            warned = True
            ctx.warn(
                f"Omitted {desc.name} rows of other projects that the API returned (likely an "
                "admin credential); results are limited to this call's project."
            )


def fetch_one(
    ctx: ExecutionContext, desc: ResourceDescriptor, ident: str, parent_id: str | None
) -> Any:
    if desc.get_fn is None:
        raise ToolError(
            ErrorCategory.UNSUPPORTED,
            f"{desc.key} has no single-item lookup; use the list with a filter.",
        )
    _check_parent(desc, parent_id)
    obj = desc.get_fn(ctx, ident, parent_id)
    if obj is None:
        raise ToolError(ErrorCategory.NOT_FOUND, f"No {desc.name} {ident!r} in this scope.")
    ensure_owned(ctx, obj, desc.owner_attr, desc.name)
    return obj


def list_tool(
    desc: ResourceDescriptor, name: str, title: str, description: str, toolset: str
) -> ToolSpec:
    """A typed list tool: the descriptor's filters become top-level arguments."""
    fields: dict[str, Any] = {}
    if desc.parent:
        fields[desc.parent] = (ResourceId, Field(description="ID of the parent resource."))
    bases: tuple[type[BaseModel], ...] = (desc.filters, ScopeArgs)
    if desc.marker_supported:
        bases = (*bases, ListControls)
    else:
        fields["limit"] = (int | None, Field(default=None, ge=1))
    args_model = create_model(f"{_camel(name)}Args", __base__=bases, **fields)
    filter_names = set(desc.filters.model_fields)

    def handler(ctx: ExecutionContext, args: Any) -> BaseModel:
        filters = desc.filters.model_validate(args.model_dump(include=filter_names))
        page: Page[Any] = list_page(
            ctx,
            desc,
            filters,
            args.limit,
            getattr(args, "marker", None),
            getattr(args, desc.parent) if desc.parent else None,
            desc.model.from_sdk,
        )
        return page

    return ToolSpec(
        name=name,
        title=title,
        description=description,
        input_model=cast("type[BaseModel]", args_model),
        output_model=Page[desc.model],  # type: ignore[name-defined]
        risk=Risk.READ,
        toolset=toolset,
        handler=handler,
        service_type=desc.service_type,
        typical_role=desc.typical_role,
        idempotent=True,
    )


def get_tool(
    desc: ResourceDescriptor,
    name: str,
    title: str,
    description: str,
    toolset: str,
    id_field: str,
) -> ToolSpec:
    fields: dict[str, Any] = {
        id_field: (NameOrId, Field(description=f"ID of the {desc.name}.")),
    }
    model = create_model(f"{_camel(name)}Args", __base__=ScopeArgs, **fields)

    def handler(ctx: ExecutionContext, args: Any) -> BaseModel:
        result: BaseModel = desc.model.from_sdk(fetch_one(ctx, desc, getattr(args, id_field), None))
        return result

    return ToolSpec(
        name=name,
        title=title,
        description=description,
        input_model=model,
        output_model=desc.model,
        risk=Risk.READ,
        toolset=toolset,
        handler=handler,
        service_type=desc.service_type,
        typical_role=desc.typical_role,
        idempotent=True,
    )


# --------------------------------------------------------------------------- writing


def control_base(risk: Risk) -> type[BaseModel]:
    return ConfirmArgs if risk == Risk.HIGH else DryRunArgs


def operation_tool(
    op: OperationDescriptor,
    name: str,
    toolset: str,
    title: str | None = None,
    description: str | None = None,
) -> ToolSpec:
    """A tool for exactly one operation: its parameters become top-level arguments."""
    model = create_model(
        f"{_camel(name)}Args", __base__=(op.params, ScopeArgs, control_base(op.risk))
    )
    param_names = set(op.params.model_fields)

    def params_of(args: Any) -> Any:
        return op.params.model_validate(args.model_dump(include=param_names))

    def handler(ctx: ExecutionContext, args: Any) -> BaseModel:
        return op.execute(ctx, params_of(args))

    def preview(ctx: ExecutionContext, args: Any) -> Preview:
        return op.preview(ctx, params_of(args))

    return ToolSpec(
        name=name,
        title=title or op.title,
        description=description or f"{op.description} (operation {op.key})",
        input_model=model,
        output_model=ActionResult,
        risk=op.risk,
        toolset=toolset,
        handler=handler,
        service_type=op.service_type,
        typical_role=op.typical_role,
        idempotent=op.idempotent,
        preview=preview,
    )


def dispatch_tool(
    *,
    name: str,
    title: str,
    description: str,
    toolset: str,
    choices: Mapping[str, OperationDescriptor],
    choice_field: str,
    choice_description: str,
    fields: Mapping[str, Any],
    params_of: Callable[[OperationDescriptor, Any], dict[str, Any]],
    max_risk: Risk,
    service_type: str | None = None,
    list_choices: bool = True,
) -> ToolSpec | None:
    """One tool over several operations; the chosen operation decides the call's risk.

    Only operations within ``max_risk`` are offered. Returns None when none are.
    """
    allowed = {k: op for k, op in sorted(choices.items()) if op.risk <= max_risk}
    if not allowed:
        return None
    ceiling = max(op.risk for op in allowed.values())
    all_fields: dict[str, Any] = {
        choice_field: (literal(list(allowed)), Field(description=choice_description)),
        **fields,
    }
    model = create_model(
        f"{_camel(name)}Args", __base__=(ScopeArgs, control_base(ceiling)), **all_fields
    )

    def chosen(args: Any) -> OperationDescriptor:
        return allowed[getattr(args, choice_field)]

    def validated(args: Any) -> tuple[OperationDescriptor, Any]:
        op = chosen(args)
        return op, validate_params(op.params, params_of(op, args), "operation parameters")

    def handler(ctx: ExecutionContext, args: Any) -> BaseModel:
        op, params = validated(args)
        return op.execute(ctx, params)

    def preview(ctx: ExecutionContext, args: Any) -> Preview:
        op, params = validated(args)
        return op.preview(ctx, params)

    lines = [description]
    if list_choices:
        lines += ["", f"Each {choice_field} has its own risk:"]
        lines += [f"- {k}: {op.risk.label}" for k, op in allowed.items()]
    return ToolSpec(
        name=name,
        title=title,
        description="\n".join(lines),
        input_model=model,
        output_model=ActionResult,
        risk=ceiling,
        toolset=toolset,
        handler=handler,
        service_type=service_type,
        typical_role="member",
        preview=preview,
        risk_for=lambda args: chosen(args).risk,
    )


def _camel(name: str) -> str:
    return "".join(part.capitalize() for part in name.split("_"))
