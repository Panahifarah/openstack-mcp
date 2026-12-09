"""Neutron write operations: ownership checks, re-checks at execution, and the requests sent."""

from __future__ import annotations

import json
from typing import Any

import pytest

from openstack_mcp.app import Application
from tests.conftest import PROJECT_A, PROJECT_B, FakeCloud
from tests.unit.test_service_tools import (
    EXT_NET,
    FIP,
    NEUTRON,
    PORT_A,
    PORT_B,
    SG,
    app_for,
    history,
)

pytestmark = pytest.mark.anyio

NET_OWN = "a0000000-0000-0000-0000-000000000001"
NET_FOREIGN = "a0000000-0000-0000-0000-000000000002"
NET_SHARED = "a0000000-0000-0000-0000-000000000003"
ROUTER = "c0000000-0000-0000-0000-000000000009"


def net(nid: str, project: str, *, shared: bool = False, external: bool = False) -> dict[str, Any]:
    return {
        "network": {
            "id": nid,
            "name": f"net-{nid[-1]}",
            "project_id": project,
            "shared": shared,
            "router:external": external,
        }
    }


def router(project: str) -> dict[str, Any]:
    return {"router": {"id": ROUTER, "name": "r", "project_id": project}}


async def op(app: Application, operation: str, params: dict[str, Any], **extra: Any) -> Any:
    spec = app.catalog.specs["execute_service_operation"]
    return await app.executor.call(spec, {"operation": operation, "params": params, **extra})


def body(cloud: FakeCloud, method: str, contains: str) -> Any:
    (request,) = history(cloud, method, contains)
    return json.loads(request.body)


# ------------------------------------------------------------------------------- ports


async def test_port_on_a_foreign_private_network_is_refused(fake_cloud: FakeCloud) -> None:
    app = app_for(fake_cloud, "high")
    fake_cloud.mocker.get(f"{NEUTRON}/networks/{NET_FOREIGN}", json=net(NET_FOREIGN, PROJECT_B))
    out = await op(app, "network.port.create", {"network_id": NET_FOREIGN, "name": "p"})
    assert out.payload["error"]["category"] == "scope_denied", out.payload
    assert not history(fake_cloud, "POST", "/ports")


async def test_port_on_a_shared_network_sends_normalised_fixed_ip(fake_cloud: FakeCloud) -> None:
    app = app_for(fake_cloud, "high")
    fake_cloud.mocker.get(
        f"{NEUTRON}/networks/{NET_SHARED}", json=net(NET_SHARED, PROJECT_B, shared=True)
    )
    fake_cloud.mocker.post(
        f"{NEUTRON}/ports",
        json={"port": {"id": PORT_A, "project_id": PROJECT_A, "fixed_ips": []}},
    )
    params = {
        "network_id": NET_SHARED,
        "name": "p",
        "ip_address": "2001:db8:0:0::0001",
        "security_group_ids": [SG],
    }
    out = await op(app, "network.port.create", params)
    assert not out.is_error, out.payload
    sent = body(fake_cloud, "POST", "/ports")["port"]
    assert sent["network_id"] == NET_SHARED
    assert sent["fixed_ips"] == [{"ip_address": "2001:db8::1"}]
    assert sent["security_groups"] == [SG]


# ---------------------------------------------------------------------- router gateway


async def test_gateway_needs_an_external_network(fake_cloud: FakeCloud) -> None:
    app = app_for(fake_cloud, "high")
    fake_cloud.mocker.get(f"{NEUTRON}/routers/{ROUTER}", json=router(PROJECT_A))
    fake_cloud.mocker.get(f"{NEUTRON}/networks/{NET_OWN}", json=net(NET_OWN, PROJECT_A))
    fake_cloud.mocker.get(f"{NEUTRON}/ports", json={"ports": []})
    fake_cloud.mocker.get(f"{NEUTRON}/floatingips", json={"floatingips": []})
    params = {"router_id": ROUTER, "external_network_id": NET_OWN}
    preview = await op(app, "network.router.set_gateway", params)
    assert preview.payload.get("status") == "preview", preview.payload
    token = preview.payload["confirmation"]["token"]
    out = await op(app, "network.router.set_gateway", params, confirmation_token=token)
    assert out.payload["error"]["category"] == "invalid_argument", out.payload
    assert not history(fake_cloud, "PUT")


async def test_gateway_is_set_on_an_owned_router(fake_cloud: FakeCloud) -> None:
    app = app_for(fake_cloud, "high")
    fake_cloud.mocker.get(f"{NEUTRON}/routers/{ROUTER}", json=router(PROJECT_A))
    fake_cloud.mocker.get(
        f"{NEUTRON}/networks/{EXT_NET}", json=net(EXT_NET, PROJECT_B, external=True)
    )
    fake_cloud.mocker.get(f"{NEUTRON}/ports", json={"ports": []})
    fake_cloud.mocker.get(f"{NEUTRON}/floatingips", json={"floatingips": []})
    fake_cloud.mocker.put(f"{NEUTRON}/routers/{ROUTER}", json=router(PROJECT_A))
    params = {"router_id": ROUTER, "external_network_id": EXT_NET}
    preview = await op(app, "network.router.set_gateway", params)
    assert preview.payload["preview"]["targets"][0]["id"] == ROUTER
    token = preview.payload["confirmation"]["token"]
    out = await op(app, "network.router.set_gateway", params, confirmation_token=token)
    assert not out.is_error, out.payload
    sent = body(fake_cloud, "PUT", f"/routers/{ROUTER}")["router"]
    assert sent["external_gateway_info"] == {"network_id": EXT_NET}


async def test_ownership_is_checked_again_at_execution(fake_cloud: FakeCloud) -> None:
    """A token from a preview of an owned router does not cover it once it is someone else's."""
    app = app_for(fake_cloud, "high")
    fake_cloud.mocker.get(f"{NEUTRON}/routers/{ROUTER}", json=router(PROJECT_A))
    fake_cloud.mocker.get(f"{NEUTRON}/ports", json={"ports": []})
    fake_cloud.mocker.get(f"{NEUTRON}/floatingips", json={"floatingips": []})
    params = {"router_id": ROUTER}
    preview = await op(app, "network.router.clear_gateway", params)
    token = preview.payload["confirmation"]["token"]
    fake_cloud.mocker.get(f"{NEUTRON}/routers/{ROUTER}", json=router(PROJECT_B))
    out = await op(app, "network.router.clear_gateway", params, confirmation_token=token)
    assert out.payload["error"]["category"] == "scope_denied", out.payload
    assert not history(fake_cloud, "PUT")


# ------------------------------------------------------------------------- floating IPs


async def test_foreign_floating_ip_cannot_be_associated(fake_cloud: FakeCloud) -> None:
    app = app_for(fake_cloud, "high")
    fake_cloud.mocker.get(
        f"{NEUTRON}/floatingips/{FIP}",
        json={
            "floatingip": {"id": FIP, "floating_ip_address": "203.0.113.5", "project_id": PROJECT_B}
        },
    )
    fake_cloud.mocker.get(
        f"{NEUTRON}/ports/{PORT_A}", json={"port": {"id": PORT_A, "project_id": PROJECT_A}}
    )
    spec = app.catalog.specs["associate_floating_ip"]
    out = await app.executor.call(spec, {"floating_ip_id": FIP, "port_id": PORT_A})
    assert out.payload["error"]["category"] == "scope_denied", out.payload
    assert not history(fake_cloud, "PUT")


async def test_floating_ip_allocation_checks_network_and_port(fake_cloud: FakeCloud) -> None:
    app = app_for(fake_cloud, "high")
    fake_cloud.mocker.get(f"{NEUTRON}/networks/{NET_OWN}", json=net(NET_OWN, PROJECT_A))
    fake_cloud.mocker.get(
        f"{NEUTRON}/networks/{EXT_NET}", json=net(EXT_NET, PROJECT_B, external=True)
    )
    fake_cloud.mocker.get(
        f"{NEUTRON}/ports/{PORT_B}", json={"port": {"id": PORT_B, "project_id": PROJECT_B}}
    )
    internal = await op(app, "network.floating_ip.create", {"floating_network_id": NET_OWN})
    assert internal.payload["error"]["category"] == "invalid_argument", internal.payload
    foreign = await op(
        app,
        "network.floating_ip.create",
        {"floating_network_id": EXT_NET, "port_id": PORT_B},
        dry_run=False,
    )
    assert foreign.payload["error"]["category"] == "scope_denied", foreign.payload
    assert not history(fake_cloud, "POST", "/floatingips")
