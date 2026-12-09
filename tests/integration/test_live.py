"""Live checks against a disposable cloud. See conftest.py for how to enable them."""

from __future__ import annotations

import ipaddress
import secrets
from typing import Any

import pytest

from openstack_mcp.security.policy import Risk
from openstack_mcp.services.base import REGISTRY
from tests.integration.conftest import ADMIN_CLOUD, PREFIX, Client, build

pytestmark = pytest.mark.anyio

# Errors that are a correct answer from a member-role credential, not a defect.
ACCEPTABLE_READ_ERRORS = {"forbidden", "not_found", "unsupported"}


def name(kind: str) -> str:
    return f"{PREFIX}-{kind}-{secrets.token_hex(2)}"


async def test_read_tools_and_resources(client: Client) -> None:
    """Every argument-free READ tool and every parentless resource type answers sensibly."""
    results: dict[str, str] = {}
    for tool, spec in sorted(client.app.catalog.specs.items()):
        required = spec.input_model.model_json_schema().get("required", [])
        if spec.risk != Risk.READ or required:
            continue
        payload = await client.raw(tool, {})
        results[tool] = payload.get("error", {}).get("category", "ok")
    for key, desc in sorted(REGISTRY.resources.items()):
        if desc.parent:
            continue
        payload = await client.raw("list_resources", {"resource": key, "limit": 5})
        results[f"list_resources:{key}"] = payload.get("error", {}).get("category", "ok")
    print("\n" + "\n".join(f"{k}: {v}" for k, v in results.items()))
    bad = {k: v for k, v in results.items() if v != "ok" and v not in ACCEPTABLE_READ_ERRORS}
    assert not bad, bad
    assert results["get_execution_scope"] == "ok"
    assert results["list_servers"] == "ok"


async def test_network_lifecycle(client: Client) -> None:
    net = (await client.ok("create_network", {"name": name("net")}))["data"]
    net_id = net["resource_id"]
    cidr = str(ipaddress.ip_network(f"10.{secrets.randbelow(200) + 20}.0.0/24"))
    subnet = (
        await client.op(
            "network.subnet.create", {"network_id": net_id, "cidr": cidr, "name": name("subnet")}
        )
    )["data"]
    router = (await client.op("network.router.create", {"name": name("router")}))["data"]
    await client.op(
        "network.router.add_interface",
        {"router_id": router["resource_id"], "subnet_id": subnet["resource_id"]},
    )

    listed = await client.ok("list_networks", {"name": net["resource_name"]})
    assert [n["id"] for n in listed["data"]["items"]] == [net_id]
    ports = await client.ok("list_ports", {"device_id": router["resource_id"]})
    assert ports["data"]["count"] == 1

    preview = await client.ok(
        "execute_service_operation",
        {
            "operation": "network.router.remove_interface",
            "params": {"router_id": router["resource_id"], "subnet_id": subnet["resource_id"]},
        },
    )
    assert preview["status"] == "preview"
    assert any("1 subnet interface" in d for d in preview["preview"]["dependencies"])
    await client.op(
        "network.router.remove_interface",
        {"router_id": router["resource_id"], "subnet_id": subnet["resource_id"]},
        confirm=True,
    )
    await client.op("network.router.delete", {"router_id": router["resource_id"]}, confirm=True)
    await client.op("network.subnet.delete", {"subnet_id": subnet["resource_id"]}, confirm=True)
    await client.op("network.network.delete", {"network_id": net_id}, confirm=True)
    gone = await client.raw("get_network", {"network_id": net_id})
    assert gone["error"]["category"] == "not_found"


async def test_security_group_rule_lifecycle(client: Client) -> None:
    sg = (await client.op("network.security_group.create", {"name": name("sg")}))["data"]
    sg_id = sg["resource_id"]
    args = {
        "security_group_id": sg_id,
        "protocol": "tcp",
        "port_range_min": 8443,
        "port_range_max": 8443,
        "remote_ip_prefix": "192.0.2.0/24",
    }
    created = await client.confirmed("create_security_group_rule", args)
    rule_id = created["data"]["resource_id"]
    rules = await client.ok(
        "list_resources",
        {"resource": "network.security_group_rule", "filters": {"security_group_id": sg_id}},
    )
    assert rule_id in [r["id"] for r in rules["data"]["items"]]
    await client.confirmed("delete_security_group_rule", {"security_group_rule_id": rule_id})
    await client.op("network.security_group.delete", {"security_group_id": sg_id}, confirm=True)


async def test_volume_lifecycle(client: Client) -> None:
    probe = await client.raw("list_volumes", {"limit": 1})
    if probe.get("error", {}).get("category") == "unsupported":
        pytest.skip("no block-storage service in this cloud's catalog")
    created = await client.ok("create_volume", {"size": 1, "name": name("vol"), "wait": True})
    vol = created["data"]
    assert vol["final"] is True, created
    assert vol["state"] == "available"
    extended = await client.ok(
        "extend_volume", {"volume_id": vol["resource_id"], "new_size": 2, "wait": True}
    )
    assert extended["data"]["final"] is True, extended
    got = await client.ok("get_volume", {"volume_id": vol["resource_id"]})
    assert got["data"]["size"] == 2
    deleted = await client.confirmed(
        "delete_volume", {"volume_id": vol["resource_id"], "wait": True}
    )
    assert deleted["data"]["final"] is True, deleted


def _pick_image(images: list[dict[str, Any]]) -> dict[str, Any] | None:
    cirros = [
        i
        for i in images
        if "cirros" in (i.get("name") or "").lower() and i.get("status") == "active"
    ]
    return cirros[0] if cirros else None


async def test_server_lifecycle(client: Client) -> None:
    images = (await client.ok("list_images", {"limit": 50}))["data"]["items"]
    image = _pick_image(images)
    if image is None:
        pytest.skip("no active cirros image in this cloud")
    flavors = (await client.ok("list_flavors", {"limit": 100}))["data"]["items"]
    flavor = min(
        (f for f in flavors if (f.get("ram") or 0) >= 128),
        key=lambda f: (f["ram"], f.get("disk") or 0),
    )
    net = (await client.ok("create_network", {"name": name("srvnet")}))["data"]
    await client.op(
        "network.subnet.create",
        {"network_id": net["resource_id"], "cidr": "10.250.0.0/24", "name": name("srvsub")},
    )
    created = await client.ok(
        "create_server",
        {
            "name": name("vm"),
            "flavor_id": flavor["id"],
            "image_id": image["id"],
            "network_ids": [net["resource_id"]],
            "wait": True,
        },
    )
    server = created["data"]
    assert server["state"] == "ACTIVE", created
    sid = server["resource_id"]

    stopped = await client.confirmed(
        "server_action", {"action": "stop", "server_id": sid, "wait": True}
    )
    assert stopped["data"]["state"] == "SHUTOFF", stopped
    started = await client.ok("server_action", {"action": "start", "server_id": sid, "wait": True})
    assert started["data"]["state"] == "ACTIVE", started

    console = await client.ok("get_server_console_output", {"server_id": sid, "length": 20})
    assert console["data"]["server_id"] == sid

    preview = await client.ok("delete_server", {"server_id": sid})
    # Nova keys addresses by network name: "fixed address 10.250.0.x on <name>".
    assert any(
        "address" in d and net["resource_name"] in d for d in preview["preview"]["dependencies"]
    ), preview
    deleted = await client.confirmed("delete_server", {"server_id": sid, "wait": True})
    assert deleted["data"]["final"] is True, deleted
    await client.op("network.network.delete", {"network_id": net["resource_id"]}, confirm=True)


async def test_confirmation_token_is_single_use(client: Client) -> None:
    sg = (await client.op("network.security_group.create", {"name": name("sg1")}))["data"]
    args = {
        "operation": "network.security_group.delete",
        "params": {"security_group_id": sg["resource_id"]},
    }
    first = await client.ok("execute_service_operation", args)
    token = first["confirmation"]["token"]
    await client.ok("execute_service_operation", {**args, "confirmation_token": token})
    again = await client.raw("execute_service_operation", {**args, "confirmation_token": token})
    assert again["error"]["category"] == "confirmation_invalid"


@pytest.mark.skipif(not ADMIN_CLOUD, reason="set OPENSTACK_MCP_IT_ADMIN_CLOUD")
async def test_admin_listings_stay_in_project() -> None:
    """With an admin credential, Neutron would return every project's ports unless pinned."""
    app = build(ADMIN_CLOUD, "read")
    try:
        admin = Client(app)
        scope = await admin.ok("get_execution_scope")
        project = scope["scope"]["project_id"]
        for tool in ("list_ports", "list_security_groups", "list_routers"):
            items = (await admin.ok(tool, {"limit": 200}))["data"]["items"]
            assert {i["project_id"] for i in items} <= {project}, tool
    finally:
        app.close()
