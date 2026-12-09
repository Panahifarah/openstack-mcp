"""Integration tests against a real, disposable OpenStack (DevStack).

They are skipped unless both are set:

- ``OPENSTACK_MCP_IT_CLOUD``: the clouds.yaml entry to use (DevStack: ``devstack``);
- ``OPENSTACK_MCP_IT_DISPOSABLE=yes``: an explicit statement that the cloud may be changed.

Optional: ``OPENSTACK_MCP_IT_ADMIN_CLOUD`` (DevStack: ``devstack-admin``) for admin-scope checks,
``OPENSTACK_MCP_IT_ALLOW_INSECURE=true`` for DevStack's plain-HTTP endpoints.

Every resource is named with a per-run prefix, and a final sweep deletes whatever a failed test
left behind, using openstacksdk directly.
"""

from __future__ import annotations

import os
import secrets
from collections.abc import Iterator
from typing import Any

import pytest

from openstack_mcp.app import Application, build_application
from openstack_mcp.config.settings import load_settings

CLOUD = os.environ.get("OPENSTACK_MCP_IT_CLOUD", "")
ADMIN_CLOUD = os.environ.get("OPENSTACK_MCP_IT_ADMIN_CLOUD", "")
ENABLED = bool(CLOUD) and os.environ.get("OPENSTACK_MCP_IT_DISPOSABLE") == "yes"
# pytest imports this file as ``conftest`` while the tests import ``tests.integration.conftest``:
# two module objects. Keep one prefix per process, or the sweep never matches the tests' names.
PREFIX = os.environ.setdefault("OPENSTACK_MCP_IT_PREFIX", f"osmcp-it-{secrets.token_hex(3)}")


def pytest_collection_modifyitems(config: Any, items: list[pytest.Item]) -> None:
    for item in items:
        if "tests/integration" in str(item.fspath):
            item.add_marker(pytest.mark.integration)
            if not ENABLED:
                item.add_marker(
                    pytest.mark.skip(
                        reason="set OPENSTACK_MCP_IT_CLOUD and OPENSTACK_MCP_IT_DISPOSABLE=yes"
                    )
                )


def build(cloud: str, max_risk: str = "high") -> Application:
    env = {
        **os.environ,
        "OS_CLOUD": cloud,
        "OPENSTACK_MCP_READ_ONLY": "false" if max_risk != "read" else "true",
        "OPENSTACK_MCP_MAX_RISK": max_risk,
        "OPENSTACK_MCP_ALLOW_INSECURE": os.environ.get("OPENSTACK_MCP_IT_ALLOW_INSECURE", "false"),
        "OPENSTACK_MCP_CALL_TIMEOUT_SECONDS": "600",
        "OPENSTACK_MCP_WAIT_TIMEOUT_SECONDS": "540",
    }
    return build_application(load_settings(env))


class Client:
    """Calls tools through the real executor and fails loudly on errors."""

    def __init__(self, app: Application) -> None:
        self.app = app

    async def raw(self, tool: str, args: dict[str, Any]) -> dict[str, Any]:
        out = await self.app.executor.call(self.app.catalog.specs[tool], args)
        return out.payload

    async def ok(self, tool: str, args: dict[str, Any] | None = None) -> dict[str, Any]:
        payload = await self.raw(tool, args or {})
        assert "error" not in payload, f"{tool}: {payload}"
        return payload

    async def confirmed(self, tool: str, args: dict[str, Any]) -> dict[str, Any]:
        """Preview, then execute with the token: the two-step flow a client follows."""
        first = await self.ok(tool, args)
        assert first["status"] == "preview", first
        token = first["confirmation"]["token"]
        return await self.ok(tool, {**args, "confirmation_token": token})

    async def op(self, operation: str, params: dict[str, Any], *, confirm: bool = False) -> Any:
        args = {"operation": operation, "params": params}
        if confirm:
            return await self.confirmed("execute_service_operation", args)
        return await self.ok("execute_service_operation", args)


@pytest.fixture(scope="session")
def anyio_backend() -> str:
    return "asyncio"


@pytest.fixture
def app() -> Iterator[Application]:
    # Per test: the executor's limiter belongs to one event loop, and each test has its own.
    application = build(CLOUD)
    yield application
    application.close()


@pytest.fixture
def client(app: Application) -> Client:
    return Client(app)


@pytest.fixture(scope="session", autouse=True)
def _sweep() -> Iterator[None]:
    """Delete anything named with this run's prefix, even after failures."""
    yield
    if not ENABLED:
        return
    import openstack

    conn = openstack.connect(cloud=CLOUD)
    left: list[str] = []

    def mine(obj: Any) -> bool:
        return str(getattr(obj, "name", "") or "").startswith(PREFIX)

    for server in conn.compute.servers():
        if mine(server):
            left.append(f"server {server.id}")
            conn.compute.delete_server(server)
            conn.compute.wait_for_delete(server, wait=300)
    for router in conn.network.routers(project_id=conn.current_project_id):
        if mine(router):
            left.append(f"router {router.id}")
            for port in conn.network.ports(
                device_id=router.id, device_owner="network:router_interface"
            ):
                for ip in port.fixed_ips:
                    conn.network.remove_interface_from_router(router, subnet=ip["subnet_id"])
            conn.network.delete_router(router)
    for fip in conn.network.ips(project_id=conn.current_project_id):
        if (fip.description or "").startswith(PREFIX):
            conn.network.delete_ip(fip)
    for net in conn.network.networks(project_id=conn.current_project_id):
        if mine(net):
            left.append(f"network {net.id}")
            for port in conn.network.ports(network_id=net.id):
                if not (port.device_owner or "").startswith("network:dhcp"):
                    conn.network.delete_port(port)
            conn.network.delete_network(net)
    for sg in conn.network.security_groups(project_id=conn.current_project_id):
        if mine(sg):
            left.append(f"security group {sg.id}")
            conn.network.delete_security_group(sg)
    for snap in conn.block_storage.snapshots() if conn.has_service("block-storage") else []:
        if mine(snap):
            left.append(f"snapshot {snap.id}")
            conn.block_storage.delete_snapshot(snap.id)
            conn.block_storage.wait_for_delete(snap, wait=300)
    for vol in conn.block_storage.volumes() if conn.has_service("block-storage") else []:
        if mine(vol):
            left.append(f"volume {vol.id}")
            conn.block_storage.delete_volume(vol.id)
    conn.close()
    if left:
        print(f"\nintegration sweep removed leftovers: {', '.join(left)}")
