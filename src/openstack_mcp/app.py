"""Application assembly: settings → security → executor → tool catalog → MCP server."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from mcp.server.lowlevel import Server

from openstack_mcp.config.settings import Settings
from openstack_mcp.core.connection import (
    ConnectionFactory,
    ConnectionManager,
    default_connection_factory,
)
from openstack_mcp.core.execution import Executor
from openstack_mcp.mcp.server import ToolCatalog, build_server
from openstack_mcp.security.audit import AuditLog
from openstack_mcp.security.confirmation import ConfirmationManager
from openstack_mcp.security.policy import PolicyEngine, Risk
from openstack_mcp.tools.spec import ToolSpec


def all_tool_specs(settings: Settings, max_risk: Risk) -> list[ToolSpec]:
    """Every tool this build offers; ToolCatalog then filters by risk and toolsets."""
    from openstack_mcp.tools.compute import compute_tools
    from openstack_mcp.tools.context import CONTEXT_TOOLS
    from openstack_mcp.tools.extended import extended_tools
    from openstack_mcp.tools.generic import build_generic_tools
    from openstack_mcp.tools.identity import identity_tools
    from openstack_mcp.tools.services import service_tools

    return [
        *CONTEXT_TOOLS,
        *build_generic_tools(settings, max_risk),
        *identity_tools(max_risk),
        *compute_tools(max_risk),
        *service_tools(settings, max_risk),
        *extended_tools(),
    ]


@dataclass
class Application:
    settings: Settings
    connections: ConnectionManager
    executor: Executor
    catalog: ToolCatalog
    server: Server[Any]

    def close(self) -> None:
        self.connections.close_all()


def build_application(
    settings: Settings,
    *,
    connection_factory: ConnectionFactory = default_connection_factory,
    specs: list[ToolSpec] | None = None,
) -> Application:
    policy = PolicyEngine(settings.profiles)
    connections = ConnectionManager(settings, connection_factory)
    executor = Executor(
        settings,
        connections,
        policy,
        ConfirmationManager(settings.confirmation_ttl_seconds),
        AuditLog(settings.audit_reads),
    )
    max_risk = policy.max_risk()
    catalog = ToolCatalog(
        specs if specs is not None else all_tool_specs(settings, max_risk), settings, max_risk
    )
    server = build_server(catalog, executor)
    return Application(settings, connections, executor, catalog, server)
