"""Dedicated tools for Neutron, Glance, Cinder and Placement, plus cross-service quotas.

Like the compute and identity tools, each one is a named view of a registered resource or
operation, so it behaves exactly like the generic path.
"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field

from openstack_mcp.config.settings import Settings
from openstack_mcp.core.errors import ErrorCategory, ToolError, normalize_exception
from openstack_mcp.core.execution import ExecutionContext
from openstack_mcp.core.scope import ScopeArgs
from openstack_mcp.security.policy import Risk
from openstack_mcp.services import block_storage as cinder
from openstack_mcp.services import compute as nova
from openstack_mcp.services import image as _glance  # noqa: F401  # registers descriptors
from openstack_mcp.services import network as neutron
from openstack_mcp.services import placement as _placement  # noqa: F401
from openstack_mcp.services.base import REGISTRY
from openstack_mcp.tools.factory import get_tool, list_tool, operation_tool, service_enabled
from openstack_mcp.tools.spec import ToolSpec

# (resource key, tool name, title, description, toolset, id field for get tools)
READS: list[tuple[str, str, str, str, str, str | None]] = [
    (
        "network.network",
        "list_networks",
        "List networks",
        "List networks: the project's own (default), shared ones, or external ones (visibility).",
        "network",
        None,
    ),
    (
        "network.network",
        "get_network",
        "Get network",
        "Show one network by ID.",
        "network",
        "network_id",
    ),
    (
        "network.subnet",
        "list_subnets",
        "List subnets",
        "List the project's subnets, or the subnets of one network.",
        "network",
        None,
    ),
    (
        "network.port",
        "list_ports",
        "List ports",
        "List the project's ports. Filter by network, device (for example a server ID) or owner.",
        "network",
        None,
    ),
    (
        "network.router",
        "list_routers",
        "List routers",
        "List the project's routers.",
        "network",
        None,
    ),
    (
        "network.floating_ip",
        "list_floating_ips",
        "List floating IPs",
        "List the project's floating IPs and what they point to.",
        "network",
        None,
    ),
    (
        "network.security_group",
        "list_security_groups",
        "List security groups",
        "List the project's security groups with their rules.",
        "network",
        None,
    ),
    (
        "image.image",
        "list_images",
        "List images",
        "List images the project can use: its own, public, community and shared.",
        "image",
        None,
    ),
    ("image.image", "get_image", "Get image", "Show one image by ID.", "image", "image_id"),
    (
        "block-storage.volume",
        "list_volumes",
        "List volumes",
        "List the project's volumes.",
        "block_storage",
        None,
    ),
    (
        "block-storage.volume",
        "get_volume",
        "Get volume",
        "Show one volume by ID, with attachments.",
        "block_storage",
        "volume_id",
    ),
    (
        "block-storage.snapshot",
        "list_volume_snapshots",
        "List volume snapshots",
        "List the project's volume snapshots.",
        "block_storage",
        None,
    ),
    (
        "block-storage.volume_type",
        "list_volume_types",
        "List volume types",
        "List the volume types available to the project.",
        "block_storage",
        None,
    ),
    (
        "placement.resource_provider",
        "list_resource_providers",
        "List resource providers",
        "List Placement resource providers (admin). Use list_resources with placement.usage "
        "or placement.inventory for one provider's details.",
        "placement",
        None,
    ),
]

# (operation key, tool name, toolset)
WRITES: list[tuple[str, str, str]] = [
    ("network.network.create", "create_network", "network"),
    ("network.floating_ip.create", "create_floating_ip", "network"),
    ("network.floating_ip.associate", "associate_floating_ip", "network"),
    ("network.floating_ip.disassociate", "disassociate_floating_ip", "network"),
    ("network.security_group_rule.create", "create_security_group_rule", "network"),
    ("network.security_group_rule.delete", "delete_security_group_rule", "network"),
    ("image.image.delete", "delete_image", "image"),
    ("block-storage.volume.create", "create_volume", "block_storage"),
    ("block-storage.volume.extend", "extend_volume", "block_storage"),
    ("block-storage.volume.delete", "delete_volume", "block_storage"),
    ("block-storage.snapshot.create", "create_volume_snapshot", "block_storage"),
    ("compute.server.attach_volume", "attach_volume", "compute"),
    ("compute.server.detach_volume", "detach_volume", "compute"),
]


class QuotaSection(BaseModel):
    limits: dict[str, Any] = Field(default_factory=dict, description="-1 means unlimited.")
    usage: dict[str, Any] | None = Field(default=None, description="In use, where reported.")
    error: str | None = Field(default=None, description="Why this service could not be read.")


class ResourceQuotas(BaseModel):
    project_id: str
    compute: QuotaSection | None = None
    network: QuotaSection | None = None
    block_storage: QuotaSection | None = None


def _section(ctx: ExecutionContext, read: Any) -> QuotaSection:
    try:
        limits, usage = read()
        return QuotaSection(limits=limits, usage=usage)
    except ToolError:
        raise
    except Exception as exc:  # noqa: BLE001 - one failing service must not hide the others
        error = normalize_exception(exc)
        ctx.warn(f"quota read failed: {error.category.value}")
        return QuotaSection(error=f"{error.category.value}: {error.message}")


def _network_usage(ctx: ExecutionContext, project_id: str) -> tuple[dict[str, Any], Any]:
    detail = neutron.network_quota(ctx, project_id)
    limits = {k: v.get("limit") if isinstance(v, dict) else v for k, v in detail.items()}
    usage = {k: v.get("used") for k, v in detail.items() if isinstance(v, dict)}
    return limits, usage or None


def _quotas(ctx: ExecutionContext, args: ScopeArgs) -> ResourceQuotas:
    if ctx.project_id is None:
        raise ToolError(ErrorCategory.SCOPE_DENIED, "This call needs a project-scoped token.")
    pid = ctx.project_id
    toolsets = ctx.settings.toolsets
    out = ResourceQuotas(project_id=pid)
    if service_enabled("compute", toolsets):

        def compute() -> tuple[dict[str, Any], Any]:
            q = nova.compute_quota(ctx, pid)
            return q.limits, q.usage

        out.compute = _section(ctx, compute)
    if service_enabled("network", toolsets):
        out.network = _section(ctx, lambda: _network_usage(ctx, pid))
    if service_enabled("block-storage", toolsets):
        out.block_storage = _section(ctx, lambda: cinder.volume_quota(ctx, pid))
    return out


def service_tools(settings: Settings, max_risk: Risk) -> list[ToolSpec]:
    res, ops = REGISTRY.resources, REGISTRY.operations
    specs: list[ToolSpec] = []
    for key, name, title, description, toolset, id_field in READS:
        desc = res[key]
        if id_field:
            specs.append(get_tool(desc, name, title, description, toolset, id_field))
        else:
            specs.append(list_tool(desc, name, title, description, toolset))
    for key, name, toolset in WRITES:
        if ops[key].risk <= max_risk:
            specs.append(operation_tool(ops[key], name, toolset))
    specs.append(
        ToolSpec(
            name="get_resource_quotas",
            title="Get resource quotas",
            description="Quota limits and usage of the scoped project for compute, network "
            "and block storage. A service that cannot be read reports its error in its own "
            "section instead of failing the whole call.",
            input_model=ScopeArgs,
            output_model=ResourceQuotas,
            risk=Risk.READ,
            toolset="context",
            handler=_quotas,
            idempotent=True,
        )
    )
    return specs
