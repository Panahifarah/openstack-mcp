"""High-level Keystone tools."""

from __future__ import annotations

from openstack_mcp.security.policy import Risk
from openstack_mcp.services import identity as _keystone  # noqa: F401  # registers descriptors
from openstack_mcp.services.base import REGISTRY
from openstack_mcp.tools.factory import get_tool, list_tool, operation_tool
from openstack_mcp.tools.spec import ToolSpec

TOOLSET = "identity"


def identity_tools(max_risk: Risk) -> list[ToolSpec]:
    res = REGISTRY.resources
    ops = REGISTRY.operations
    specs = [
        list_tool(
            res["identity.project"],
            "list_projects",
            "List projects",
            "List the projects the credential can see.",
            TOOLSET,
        ),
        get_tool(
            res["identity.project"],
            "get_project",
            "Get project",
            "Show one project by ID.",
            TOOLSET,
            "project_id",
        ),
        list_tool(
            res["identity.user"],
            "list_users",
            "List users",
            "List users (never passwords). Usually needs an admin or manager role.",
            TOOLSET,
        ),
        list_tool(
            res["identity.role_assignment"],
            "list_role_assignments",
            "List role assignments",
            "List who has which role on which project or domain. Filter by user, "
            "group, role or scope; set effective=true to expand group memberships.",
            TOOLSET,
        ),
    ]
    for key, name in (
        ("identity.role.grant", "grant_project_role"),
        ("identity.role.revoke", "revoke_project_role"),
    ):
        op = ops[key]
        if op.risk <= max_risk:
            specs.append(operation_tool(op, name, TOOLSET))
    return specs
