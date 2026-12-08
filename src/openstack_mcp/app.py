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
from openstack_mcp.security.policy import PolicyEngine
from openstack_mcp.tools.spec import ToolSpec


def all_tool_specs() -> list[ToolSpec]:
    from openstack_mcp.tools.context import CONTEXT_TOOLS

    return [*CONTEXT_TOOLS]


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
    catalog = ToolCatalog(
        specs if specs is not None else all_tool_specs(), settings, policy.max_risk()
    )
    server = build_server(catalog, executor)
    return Application(settings, connections, executor, catalog, server)
