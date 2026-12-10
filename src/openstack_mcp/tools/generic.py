"""Generic tools over every registered resource and operation.

They reach exactly what the adapters declare: there is no free-form path, URL or method.
"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict, Field, create_model

from openstack_mcp.config.settings import Settings
from openstack_mcp.core.execution import ExecutionContext
from openstack_mcp.core.pagination import Page
from openstack_mcp.core.scope import ScopeArgs
from openstack_mcp.security.policy import Risk
from openstack_mcp.services.base import REGISTRY, NameOrId, ResourceId, validate_params
from openstack_mcp.tools.factory import (
    ListControls,
    dispatch_tool,
    fetch_one,
    list_page,
    literal,
    service_enabled,
)
from openstack_mcp.tools.spec import ToolSpec

TOOLSET = "generic"


class ServiceFilter(BaseModel):
    model_config = ConfigDict(extra="forbid")

    service_type: str | None = Field(
        default=None, max_length=64, description="Only this service, e.g. compute."
    )


class ResourceTypeInfo(BaseModel):
    resource: str
    description: str
    typical_role: str
    parent: str | None = Field(description="Required parent_id meaning, if any.")
    get_supported: bool
    marker_supported: bool
    filters_schema: dict[str, Any]


class ResourceTypeList(BaseModel):
    resource_types: list[ResourceTypeInfo]


class OperationInfo(BaseModel):
    operation: str
    title: str
    description: str
    risk: str
    allowed: bool = Field(description="Whether this server's policy allows it on some cloud.")
    typical_role: str
    params_schema: dict[str, Any]


class OperationList(BaseModel):
    operations: list[OperationInfo]


class ResourceItem(BaseModel):
    resource: str
    item: dict[str, Any]


def build_generic_tools(settings: Settings, max_risk: Risk) -> list[ToolSpec]:
    toolsets = settings.toolsets
    resources = {
        k: d
        for k, d in sorted(REGISTRY.resources.items())
        if service_enabled(d.service_type, toolsets)
    }
    operations = {
        k: o
        for k, o in sorted(REGISTRY.operations.items())
        if service_enabled(o.service_type, toolsets)
    }
    if not resources:
        return []
    specs: list[ToolSpec] = []

    # ---------------------------------------------------------------- list_resource_types
    def list_types(ctx: ExecutionContext, args: ServiceFilter) -> ResourceTypeList:
        items = [
            ResourceTypeInfo(
                resource=k,
                description=d.description,
                typical_role=d.typical_role,
                parent=d.parent,
                get_supported=d.get_fn is not None,
                marker_supported=d.marker_supported,
                filters_schema=d.filters.model_json_schema(),
            )
            for k, d in resources.items()
            if args.service_type in (None, d.service_type)
        ]
        return ResourceTypeList(resource_types=items)

    specs.append(
        ToolSpec(
            name="list_resource_types",
            title="List resource types",
            description="List the resource types list_resources and get_resource can read, "
            "with each type's filters as JSON Schema.",
            input_model=ServiceFilter,
            output_model=ResourceTypeList,
            risk=Risk.READ,
            toolset=TOOLSET,
            handler=list_types,
            uses_cloud=False,
            idempotent=True,
        )
    )

    # ---------------------------------------------------------------- list_resources
    list_args = create_model(
        "ListResourcesArgs",
        __base__=(ScopeArgs, ListControls),
        resource=(literal(list(resources)), Field(description="Resource type to list.")),
        filters=(
            dict[str, Any],
            Field(
                default_factory=dict,
                description="Filters, validated against the type's filters_schema.",
            ),
        ),
        parent_id=(ResourceId | None, Field(default=None, description="Parent resource ID.")),
    )

    def list_resources(ctx: ExecutionContext, args: Any) -> Page[dict[str, Any]]:
        desc = resources[args.resource]
        filters = validate_params(desc.filters, args.filters, "filters")
        page: Page[dict[str, Any]] = list_page(
            ctx,
            desc,
            filters,
            args.limit,
            args.marker,
            args.parent_id,
            lambda o: desc.model.from_sdk(o).model_dump(mode="json"),
        )
        return page

    specs.append(
        ToolSpec(
            name="list_resources",
            title="List resources",
            description="List resources of any registered type in the current scope. Use "
            "list_resource_types for types and filters. Prefer a dedicated tool (for example "
            "list_servers) when one exists.",
            input_model=list_args,
            output_model=Page[dict[str, Any]],
            risk=Risk.READ,
            toolset=TOOLSET,
            handler=list_resources,
            idempotent=True,
        )
    )

    # ---------------------------------------------------------------- get_resource
    gettable = [k for k, d in resources.items() if d.get_fn is not None]
    if gettable:
        get_args = create_model(
            "GetResourceArgs",
            __base__=ScopeArgs,
            resource=(literal(gettable), Field(description="Resource type.")),
            id=(NameOrId, Field(description="Resource ID.")),
            parent_id=(
                ResourceId | None,
                Field(default=None, description="Parent resource ID, for types that have one."),
            ),
        )

        def get_resource(ctx: ExecutionContext, args: Any) -> ResourceItem:
            desc = resources[args.resource]
            obj = fetch_one(ctx, desc, args.id, args.parent_id)
            return ResourceItem(
                resource=args.resource, item=desc.model.from_sdk(obj).model_dump(mode="json")
            )

        specs.append(
            ToolSpec(
                name="get_resource",
                title="Get resource",
                description="Show one resource of any registered type by ID.",
                input_model=get_args,
                output_model=ResourceItem,
                risk=Risk.READ,
                toolset=TOOLSET,
                handler=get_resource,
                idempotent=True,
            )
        )

    # ---------------------------------------------------------------- list_operations
    def list_ops(ctx: ExecutionContext, args: ServiceFilter) -> OperationList:
        items = [
            OperationInfo(
                operation=k,
                title=o.title,
                description=o.description,
                risk=o.risk.label,
                allowed=o.risk <= max_risk,
                typical_role=o.typical_role,
                params_schema=o.params.model_json_schema(),
            )
            for k, o in operations.items()
            if args.service_type in (None, o.service_type)
        ]
        return OperationList(operations=items)

    if operations:
        specs.append(
            ToolSpec(
                name="list_operations",
                title="List operations",
                description="List the operations execute_service_operation can run, with their "
                "risk, whether policy allows them, and their parameters as JSON Schema.",
                input_model=ServiceFilter,
                output_model=OperationList,
                risk=Risk.READ,
                toolset=TOOLSET,
                handler=list_ops,
                uses_cloud=False,
                idempotent=True,
            )
        )

    # ---------------------------------------------------------------- execute_service_operation
    execute = dispatch_tool(
        name="execute_service_operation",
        title="Execute service operation",
        description="Run one registered operation with `params` validated against its "
        "params_schema. Call list_operations first: it gives each operation's risk and "
        "parameters. Prefer a dedicated tool when one exists.",
        toolset=TOOLSET,
        choices=operations,
        choice_field="operation",
        choice_description="Operation key, e.g. compute.server.start.",
        fields={
            "params": (
                dict[str, Any],
                Field(default_factory=dict, description="Operation parameters."),
            )
        },
        params_of=lambda op, args: dict(args.params),
        max_risk=max_risk,
        list_choices=False,
    )
    if execute is not None and max_risk > Risk.READ:
        specs.append(execute)
    return specs
