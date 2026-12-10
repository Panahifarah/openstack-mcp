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


# ----------------------------------------------------------------- previews and requests

SUBNET = "5b000000-0000-0000-0000-00000000000a"
RULE = "5d000000-0000-0000-0000-00000000000b"


async def confirmed(app: Application, operation: str, params: dict[str, Any]) -> Any:
    """Preview, then confirm with the token when the operation asks for one."""
    out = await op(app, operation, params)
    if out.payload.get("status") != "preview":
        return out
    return await op(app, operation, params, confirmation_token=out.payload["confirmation"]["token"])


def ports(cloud: FakeCloud, *owners: str) -> None:
    rows = [
        {"id": f"p{i}", "device_owner": o, "project_id": PROJECT_A} for i, o in enumerate(owners)
    ]
    cloud.mocker.get(f"{NEUTRON}/ports", json={"ports": rows})


async def test_network_create_sets_tags(fake_cloud: FakeCloud) -> None:
    app = app_for(fake_cloud, "medium")
    fake_cloud.mocker.post(f"{NEUTRON}/networks", json=net(NET_OWN, PROJECT_A))
    fake_cloud.mocker.put(f"{NEUTRON}/networks/{NET_OWN}/tags", json={"tags": ["a", "b"]})
    out = await op(app, "network.network.create", {"name": "n", "mtu": 1450, "tags": ["a", "b"]})
    assert not out.is_error, out.payload
    sent = body(fake_cloud, "POST", "/networks")["network"]
    assert sent == {"name": "n", "mtu": 1450}
    assert body(fake_cloud, "PUT", "/tags") == {"tags": ["a", "b"]}


async def test_network_delete_preview_and_delete(fake_cloud: FakeCloud) -> None:
    app = app_for(fake_cloud, "high")
    shared = net(NET_OWN, PROJECT_A, shared=True)
    shared["network"]["subnets"] = [SUBNET, "x"]
    fake_cloud.mocker.get(f"{NEUTRON}/networks/{NET_OWN}", json=shared)
    ports(fake_cloud, "compute:nova", "network:dhcp", "")
    fake_cloud.mocker.delete(f"{NEUTRON}/networks/{NET_OWN}", status_code=204)
    preview = await op(app, "network.network.delete", {"network_id": NET_OWN})
    assert preview.payload["preview"]["dependencies"] == [
        "2 subnet(s) are deleted with the network",
        "3 port(s) on the network (owners: compute:nova, network:dhcp, unbound)",
        "servers are attached: deletion fails until their ports are removed",
        "the network is shared with other projects",
    ]
    assert history(fake_cloud, "GET", "/ports")[0].qs["network_id"] == [NET_OWN]
    out = await confirmed(app, "network.network.delete", {"network_id": NET_OWN})
    assert not out.is_error, out.payload
    assert len(history(fake_cloud, "DELETE", NET_OWN)) == 1


async def test_subnet_create_checks_version_and_owner(fake_cloud: FakeCloud) -> None:
    app = app_for(fake_cloud, "medium")
    fake_cloud.mocker.get(f"{NEUTRON}/networks/{NET_OWN}", json=net(NET_OWN, PROJECT_A))
    fake_cloud.mocker.get(f"{NEUTRON}/networks/{NET_FOREIGN}", json=net(NET_FOREIGN, PROJECT_B))
    subnet = {"subnet": {"id": SUBNET, "cidr": "10.0.0.0/24", "project_id": PROJECT_A}}
    fake_cloud.mocker.post(f"{NEUTRON}/subnets", json=subnet)
    v6 = {"network_id": NET_OWN, "cidr": "2001:db8::/64"}
    out = await op(app, "network.subnet.create", v6)
    assert out.payload["error"]["category"] == "invalid_argument", out.payload
    foreign = {"network_id": NET_FOREIGN, "cidr": "10.0.0.0/24"}
    out = await op(app, "network.subnet.create", foreign)
    assert out.payload["error"]["category"] == "scope_denied", out.payload
    params = {
        "network_id": NET_OWN,
        "cidr": "10.0.0.0/24",
        "name": "s",
        "disable_gateway": True,
        "dns_nameservers": ["192.0.2.53"],
    }
    out = await op(app, "network.subnet.create", params)
    assert not out.is_error, out.payload
    assert out.payload["data"]["detail"]["cidr"] == "10.0.0.0/24"
    sent = body(fake_cloud, "POST", "/subnets")["subnet"]
    assert sent == {
        "network_id": NET_OWN,
        "cidr": "10.0.0.0/24",
        "ip_version": 4,
        "enable_dhcp": True,
        "name": "s",
        "gateway_ip": None,
        "dns_nameservers": ["192.0.2.53"],
    }


async def test_subnet_delete_preview_counts_ports(fake_cloud: FakeCloud) -> None:
    app = app_for(fake_cloud, "high")
    subnet = {"subnet": {"id": SUBNET, "project_id": PROJECT_A}}
    fake_cloud.mocker.get(f"{NEUTRON}/subnets/{SUBNET}", json=subnet)
    ports(fake_cloud)
    out = await op(app, "network.subnet.delete", {"subnet_id": SUBNET})
    assert out.payload["preview"]["dependencies"] == ["no ports have addresses in this subnet"]
    ports(fake_cloud, "compute:nova", "compute:nova")
    out = await op(app, "network.subnet.delete", {"subnet_id": SUBNET})
    deps = out.payload["preview"]["dependencies"]
    assert deps == ["2 port(s) have addresses in this subnet (owners: compute:nova)"]
    assert history(fake_cloud, "GET", "/ports")[0].qs["fixed_ips"] == [f"subnet_id={SUBNET}"]


async def test_port_delete_preview(fake_cloud: FakeCloud) -> None:
    app = app_for(fake_cloud, "high")
    port = {"id": PORT_A, "project_id": PROJECT_A, "device_owner": "network:router_interface"}
    fake_cloud.mocker.get(f"{NEUTRON}/ports/{PORT_A}", json={"port": {**port, "device_id": "r1"}})
    fip = {"id": FIP, "floating_ip_address": "203.0.113.5", "project_id": PROJECT_A}
    fake_cloud.mocker.get(f"{NEUTRON}/floatingips", json={"floatingips": [fip]})
    fake_cloud.mocker.delete(f"{NEUTRON}/ports/{PORT_A}", status_code=204)
    preview = await op(app, "network.port.delete", {"port_id": PORT_A})
    assert preview.payload["preview"]["dependencies"] == [
        "bound to network:router_interface r1",
        "this is an infrastructure port (router, DHCP); deleting it breaks networking",
        "floating IP 203.0.113.5 is disassociated",
    ]
    out = await confirmed(app, "network.port.delete", {"port_id": PORT_A})
    assert not out.is_error, out.payload
    assert len(history(fake_cloud, "DELETE", PORT_A)) == 1


async def test_unbound_port_preview(fake_cloud: FakeCloud) -> None:
    app = app_for(fake_cloud, "high")
    port = {"id": PORT_A, "project_id": PROJECT_A, "device_owner": ""}
    fake_cloud.mocker.get(f"{NEUTRON}/ports/{PORT_A}", json={"port": port})
    fake_cloud.mocker.get(f"{NEUTRON}/floatingips", json={"floatingips": []})
    out = await op(app, "network.port.delete", {"port_id": PORT_A})
    assert out.payload["preview"]["dependencies"] == ["the port is not bound to any device"]


async def test_router_create_and_preview(fake_cloud: FakeCloud) -> None:
    app = app_for(fake_cloud, "high")
    fake_cloud.mocker.get(f"{NEUTRON}/networks/{NET_OWN}", json=net(NET_OWN, PROJECT_A))
    fake_cloud.mocker.get(
        f"{NEUTRON}/networks/{EXT_NET}", json=net(EXT_NET, PROJECT_B, external=True)
    )
    fake_cloud.mocker.post(f"{NEUTRON}/routers", json=router(PROJECT_A))
    out = await op(app, "network.router.create", {"name": "r", "external_network_id": NET_OWN})
    assert out.payload["error"]["category"] == "invalid_argument", out.payload
    params = {"name": "r", "external_network_id": EXT_NET, "description": "d"}
    out = await op(app, "network.router.create", params)
    assert not out.is_error, out.payload
    sent = body(fake_cloud, "POST", "/routers")["router"]
    assert sent == {
        "name": "r",
        "description": "d",
        "external_gateway_info": {"network_id": EXT_NET},
    }

    gateway = router(PROJECT_A)
    gateway["router"]["external_gateway_info"] = {"network_id": EXT_NET}
    fake_cloud.mocker.get(f"{NEUTRON}/routers/{ROUTER}", json=gateway)
    ports(fake_cloud, "network:router_interface")
    fip = {"id": FIP, "floating_ip_address": "203.0.113.5", "project_id": PROJECT_A}
    fake_cloud.mocker.get(f"{NEUTRON}/floatingips", json={"floatingips": [fip]})
    preview = await op(app, "network.router.delete", {"router_id": ROUTER})
    assert preview.payload["preview"]["dependencies"] == [
        f"external gateway on network {EXT_NET}",
        "1 subnet interface(s)",
        "1 floating IP(s) route through this router",
    ]
    fips = history(fake_cloud, "GET", "/floatingips")[0].qs
    assert (fips["router_id"], fips["project_id"]) == ([ROUTER], [PROJECT_A])
    fake_cloud.mocker.delete(f"{NEUTRON}/routers/{ROUTER}", status_code=204)
    out = await confirmed(app, "network.router.delete", {"router_id": ROUTER})
    assert not out.is_error, out.payload
    assert len(history(fake_cloud, "DELETE", ROUTER)) == 1


async def test_router_interfaces(fake_cloud: FakeCloud) -> None:
    app = app_for(fake_cloud, "high")
    fake_cloud.mocker.get(f"{NEUTRON}/routers/{ROUTER}", json=router(PROJECT_A))
    foreign = {"subnet": {"id": SUBNET, "project_id": PROJECT_B}}
    fake_cloud.mocker.get(f"{NEUTRON}/subnets/{SUBNET}", json=foreign)
    ports(fake_cloud)
    fake_cloud.mocker.get(f"{NEUTRON}/floatingips", json={"floatingips": []})
    params = {"router_id": ROUTER, "subnet_id": SUBNET}
    out = await confirmed(app, "network.router.add_interface", params)
    assert out.payload["error"]["category"] == "scope_denied", out.payload
    assert not history(fake_cloud, "PUT")

    own = {"subnet": {"id": SUBNET, "project_id": PROJECT_A}}
    fake_cloud.mocker.get(f"{NEUTRON}/subnets/{SUBNET}", json=own)
    for action in ("add", "remove"):
        url = f"{NEUTRON}/routers/{ROUTER}/{action}_router_interface"
        fake_cloud.mocker.put(url, json={"id": ROUTER, "subnet_id": SUBNET})
        out = await confirmed(app, f"network.router.{action}_interface", params)
        assert not out.is_error, (action, out.payload)
        assert body(fake_cloud, "PUT", f"/{action}_router_interface") == {"subnet_id": SUBNET}


async def test_clear_gateway_sends_empty_gateway(fake_cloud: FakeCloud) -> None:
    app = app_for(fake_cloud, "high")
    fake_cloud.mocker.get(f"{NEUTRON}/routers/{ROUTER}", json=router(PROJECT_A))
    ports(fake_cloud)
    fake_cloud.mocker.get(f"{NEUTRON}/floatingips", json={"floatingips": []})
    fake_cloud.mocker.put(f"{NEUTRON}/routers/{ROUTER}", json=router(PROJECT_A))
    out = await confirmed(app, "network.router.clear_gateway", {"router_id": ROUTER})
    assert not out.is_error, out.payload
    assert body(fake_cloud, "PUT", f"/routers/{ROUTER}") == {
        "router": {"external_gateway_info": {}}
    }


def floating_ip(cloud: FakeCloud, **extra: Any) -> None:
    fip = {"id": FIP, "floating_ip_address": "203.0.113.5", "project_id": PROJECT_A, **extra}
    cloud.mocker.get(f"{NEUTRON}/floatingips/{FIP}", json={"floatingip": fip})
    cloud.mocker.put(f"{NEUTRON}/floatingips/{FIP}", json={"floatingip": fip})


async def test_floating_ip_disassociate_and_release(fake_cloud: FakeCloud) -> None:
    app = app_for(fake_cloud, "high")
    details = {"device_owner": "compute:nova", "device_id": "vm1"}
    floating_ip(fake_cloud, port_id=PORT_A, port_details=details)
    fake_cloud.mocker.delete(f"{NEUTRON}/floatingips/{FIP}", status_code=204)
    preview = await op(app, "network.floating_ip.disassociate", {"floating_ip_id": FIP})
    deps = preview.payload["preview"]["dependencies"]
    assert deps == [f"currently associated with port {PORT_A} (compute:nova vm1)"]
    out = await confirmed(app, "network.floating_ip.disassociate", {"floating_ip_id": FIP})
    assert not out.is_error, out.payload
    assert body(fake_cloud, "PUT", f"/floatingips/{FIP}") == {"floatingip": {"port_id": None}}
    out = await confirmed(app, "network.floating_ip.delete", {"floating_ip_id": FIP})
    assert not out.is_error, out.payload
    assert len(history(fake_cloud, "DELETE", FIP)) == 1


async def test_floating_ip_associate_previews_the_new_port(fake_cloud: FakeCloud) -> None:
    app = app_for(fake_cloud, "high")
    floating_ip(fake_cloud)
    port = {"id": PORT_A, "project_id": PROJECT_A, "device_owner": "compute:nova"}
    port_body = {"port": {**port, "device_id": "vm1", "security_groups": [SG]}}
    fake_cloud.mocker.get(f"{NEUTRON}/ports/{PORT_A}", json=port_body)
    params = {"floating_ip_id": FIP, "port_id": PORT_A, "fixed_ip_address": "10.0.0.5"}
    preview = await op(app, "network.floating_ip.associate", params)
    assert preview.payload["preview"]["dependencies"] == [
        "currently not associated",
        f"new port {PORT_A} on device compute:nova vm1",
        f"security groups on the new port: {SG}",
    ]
    out = await confirmed(app, "network.floating_ip.associate", params)
    assert not out.is_error, out.payload
    sent = body(fake_cloud, "PUT", f"/floatingips/{FIP}")["floatingip"]
    assert sent == {"port_id": PORT_A, "fixed_ip_address": "10.0.0.5"}


def security_group(cloud: FakeCloud, name: str = "web", project: str = PROJECT_A) -> None:
    sg = {"id": SG, "name": name, "project_id": project, "security_group_rules": [{}, {}]}
    cloud.mocker.get(f"{NEUTRON}/security-groups/{SG}", json={"security_group": sg})


async def test_security_group_create_and_delete(fake_cloud: FakeCloud) -> None:
    app = app_for(fake_cloud, "high")
    security_group(fake_cloud, "default")
    ports(fake_cloud, "compute:nova")
    made = {"security_group": {"id": SG, "name": "web", "project_id": PROJECT_A}}
    fake_cloud.mocker.post(f"{NEUTRON}/security-groups", json=made)
    fake_cloud.mocker.delete(f"{NEUTRON}/security-groups/{SG}", status_code=204)
    out = await op(app, "network.security_group.create", {"name": "web"})
    assert not out.is_error, out.payload
    preview = await op(app, "network.security_group.delete", {"security_group_id": SG})
    assert preview.payload["preview"]["dependencies"] == [
        "2 rule(s) in the group",
        "this is the project's default security group",
        "1 port(s) use the group",
    ]
    query = history(fake_cloud, "GET", "/ports")[0].qs
    assert (query["security_groups"], query["project_id"]) == ([SG], [PROJECT_A])
    out = await confirmed(app, "network.security_group.delete", {"security_group_id": SG})
    assert not out.is_error, out.payload
    assert len(history(fake_cloud, "DELETE", SG)) == 1


async def test_rule_create_preview_warns_about_open_ports(fake_cloud: FakeCloud) -> None:
    app = app_for(fake_cloud, "high")
    security_group(fake_cloud)
    ports(fake_cloud)
    created = {"security_group_rule": {"id": RULE, "project_id": PROJECT_A}}
    fake_cloud.mocker.post(f"{NEUTRON}/security-group-rules", json=created)
    params = {
        "security_group_id": SG,
        "protocol": "tcp",
        "port_range_min": 8000,
        "port_range_max": 8080,
        "remote_ip_prefix": "0.0.0.0/0",
    }
    preview = await op(app, "network.security_group_rule.create", params)
    deps = preview.payload["preview"]["dependencies"]
    assert deps[:2] == [
        "WARNING: this opens the ports to the whole Internet",
        "new rule: ingress IPv4 tcp ports 8000-8080 from 0.0.0.0/0",
    ]
    narrow = {**params, "remote_ip_prefix": "192.0.2.7", "port_range_max": None}
    narrow = {k: v for k, v in narrow.items() if v is not None}
    preview = await op(app, "network.security_group_rule.create", narrow)
    deps = preview.payload["preview"]["dependencies"]
    assert deps[0] == "new rule: ingress IPv4 tcp port 8000 from 192.0.2.7/32"
    out = await confirmed(app, "network.security_group_rule.create", narrow)
    assert not out.is_error, out.payload
    sent = body(fake_cloud, "POST", "/security-group-rules")["security_group_rule"]
    assert sent["remote_ip_prefix"] == "192.0.2.7/32"
    assert sent["security_group_id"] == SG


async def test_rule_with_two_remotes_is_refused(fake_cloud: FakeCloud) -> None:
    app = app_for(fake_cloud, "high")
    security_group(fake_cloud)
    ports(fake_cloud)
    params = {"security_group_id": SG, "remote_ip_prefix": "10.0.0.0/8", "remote_group_id": SG}
    out = await confirmed(app, "network.security_group_rule.create", params)
    assert out.payload["error"]["category"] == "invalid_argument", out.payload
    assert not history(fake_cloud, "POST", "/security-group-rules")


async def test_foreign_rule_cannot_be_deleted(fake_cloud: FakeCloud) -> None:
    app = app_for(fake_cloud, "high")
    rule = {"id": RULE, "project_id": PROJECT_B, "direction": "ingress", "security_group_id": SG}
    url = f"{NEUTRON}/security-group-rules/{RULE}"
    fake_cloud.mocker.get(url, json={"security_group_rule": rule})
    fake_cloud.mocker.delete(url, status_code=204)
    params = {"security_group_rule_id": RULE}
    out = await confirmed(app, "network.security_group_rule.delete", params)
    assert out.payload["error"]["category"] == "scope_denied", out.payload
    own = {**rule, "project_id": PROJECT_A, "protocol": "tcp", "port_range_min": 22}
    fake_cloud.mocker.get(url, json={"security_group_rule": {**own, "port_range_max": 22}})
    preview = await op(app, "network.security_group_rule.delete", params)
    assert (
        preview.payload["preview"]["targets"][0]["name"] == f"ingress tcp 22-22 any in group {SG}"
    )
    out = await confirmed(app, "network.security_group_rule.delete", params)
    assert not out.is_error, out.payload
    assert len(history(fake_cloud, "DELETE", RULE)) == 1
