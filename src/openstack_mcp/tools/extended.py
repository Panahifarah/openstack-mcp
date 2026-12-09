"""Dedicated read tools for Octavia, Designate, Heat and Swift.

Their writes are reachable through ``execute_service_operation`` only, which keeps the tool
listing small; ``list_operations`` describes them.
"""

from __future__ import annotations

from openstack_mcp.services import dns as _dns  # noqa: F401  # registers descriptors
from openstack_mcp.services import load_balancer as _octavia  # noqa: F401
from openstack_mcp.services import object_store as _swift  # noqa: F401
from openstack_mcp.services import orchestration as _heat  # noqa: F401
from openstack_mcp.services.base import REGISTRY
from openstack_mcp.tools.factory import get_tool, list_tool
from openstack_mcp.tools.spec import ToolSpec

# (resource key, tool name, title, description, toolset, id field for get tools)
READS: list[tuple[str, str, str, str, str, str | None]] = [
    (
        "load-balancer.load_balancer",
        "list_load_balancers",
        "List load balancers",
        "List the project's load balancers with VIP and status.",
        "load_balancer",
        None,
    ),
    (
        "load-balancer.load_balancer",
        "get_load_balancer",
        "Get load balancer",
        "Show one load balancer with its listener and pool IDs.",
        "load_balancer",
        "load_balancer_id",
    ),
    ("dns.zone", "list_dns_zones", "List DNS zones", "List the project's DNS zones.", "dns", None),
    (
        "dns.recordset",
        "list_dns_recordsets",
        "List DNS record sets",
        "List the record sets of one zone. Filter by name, type or record data.",
        "dns",
        None,
    ),
    (
        "orchestration.stack",
        "list_stacks",
        "List stacks",
        "List the project's Heat stacks with status.",
        "orchestration",
        None,
    ),
    (
        "orchestration.stack",
        "get_stack",
        "Get stack",
        "Show one stack's status and reason. Parameters and outputs are never returned.",
        "orchestration",
        "stack_id",
    ),
    (
        "orchestration.stack_event",
        "list_stack_events",
        "List stack events",
        "List a stack's events: which resource changed or failed, and why.",
        "orchestration",
        None,
    ),
    (
        "object-store.container",
        "list_containers",
        "List containers",
        "List the project's object storage containers with object counts and size.",
        "object_store",
        None,
    ),
    (
        "object-store.object",
        "list_objects",
        "List objects",
        'List object names and sizes in a container (never content). Use delimiter "/" for '
        "one folder level.",
        "object_store",
        None,
    ),
]


def extended_tools() -> list[ToolSpec]:
    res = REGISTRY.resources
    specs: list[ToolSpec] = []
    for key, name, title, description, toolset, id_field in READS:
        if id_field:
            specs.append(get_tool(res[key], name, title, description, toolset, id_field))
        else:
            specs.append(list_tool(res[key], name, title, description, toolset))
    return specs
