"""Placement adapter: read-only. Placement's default policy allows only admins.

Changing inventories, allocations or traits can break scheduling for the whole cloud, so no
write operation is offered.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from pydantic import Field

from openstack_mcp.services.base import REGISTRY, Args, ResourceDescriptor, SdkModel

if TYPE_CHECKING:
    from openstack_mcp.core.execution import ExecutionContext

SERVICE = "placement"


class ResourceProvider(SdkModel):
    id: str
    name: str | None = None
    generation: int | None = None
    parent_provider_id: str | None = None
    root_provider_id: str | None = None


class ResourceClass(SdkModel):
    name: str


class Trait(SdkModel):
    name: str


class Inventory(SdkModel):
    resource_class: str
    total: int | None = None
    reserved: int | None = None
    min_unit: int | None = None
    max_unit: int | None = None
    step_size: int | None = None
    allocation_ratio: float | None = None


class Usage(SdkModel):
    resource_class: str
    used: int


class ProviderFilters(Args):
    name: str | None = Field(default=None, max_length=255)
    in_tree: str | None = Field(default=None, max_length=64, description="Root provider UUID.")
    member_of: str | None = Field(default=None, max_length=1024, description="in:AGG1,AGG2")
    required: str | None = Field(
        default=None, max_length=1024, description="Traits, e.g. HW_CPU_X86_AVX2"
    )
    resources: str | None = Field(
        default=None, max_length=1024, description="e.g. VCPU:2,MEMORY_MB:1024"
    )


class TraitFilters(Args):
    name: str | None = Field(default=None, max_length=255, description="e.g. startswith:CUSTOM_")
    associated: bool | None = None


def _usages(ctx: ExecutionContext, q: dict[str, Any], parent: str | None) -> Any:
    provider = ctx.conn.placement.fetch_resource_provider_usages(parent or "")
    usages = provider.usages or {}
    return [{"resource_class": k, "used": v} for k, v in sorted(usages.items())]


REGISTRY.resource(
    ResourceDescriptor(
        SERVICE,
        "resource_provider",
        "Resource providers (compute nodes, pools).",
        ResourceProvider,
        list_fn=lambda ctx, q, p: ctx.conn.placement.resource_providers(**q),
        get_fn=lambda ctx, i, p: ctx.conn.placement.get_resource_provider(i),
        filters=ProviderFilters,
        typical_role="admin",
    )
)
REGISTRY.resource(
    ResourceDescriptor(
        SERVICE,
        "inventory",
        "Inventory of a resource provider.",
        Inventory,
        list_fn=lambda ctx, q, p: ctx.conn.placement.resource_provider_inventories(p or ""),
        parent="resource_provider_id",
        typical_role="admin",
    )
)
REGISTRY.resource(
    ResourceDescriptor(
        SERVICE,
        "usage",
        "Current usage of a resource provider per resource class.",
        Usage,
        list_fn=_usages,
        parent="resource_provider_id",
        typical_role="admin",
    )
)
REGISTRY.resource(
    ResourceDescriptor(
        SERVICE,
        "resource_class",
        "Resource classes (VCPU, MEMORY_MB, custom).",
        ResourceClass,
        list_fn=lambda ctx, q, p: ctx.conn.placement.resource_classes(),
        typical_role="admin",
    )
)
REGISTRY.resource(
    ResourceDescriptor(
        SERVICE,
        "trait",
        "Traits (capabilities) known to Placement.",
        Trait,
        list_fn=lambda ctx, q, p: ctx.conn.placement.traits(**q),
        filters=TraitFilters,
        typical_role="admin",
    )
)
