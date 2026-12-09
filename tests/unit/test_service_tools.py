"""Neutron, Glance, Cinder and Placement tools against mocked API responses."""

from __future__ import annotations

from typing import Any

import pytest

from openstack_mcp.app import Application, build_application
from tests.conftest import PROJECT_A, PROJECT_B, SERVICES, FakeCloud, make_settings

pytestmark = pytest.mark.anyio

NEUTRON = "https://neutron.example.com/v2.0"
GLANCE = "https://glance.example.com/v2"
CINDER = SERVICES["block-storage"]
PLACEMENT = "https://placement.example.com"
NOVA = "https://nova.example.com/v2.1"

SG = "5e000000-0000-0000-0000-000000000001"
PORT_A = "9a000000-0000-0000-0000-000000000001"
PORT_B = "9b000000-0000-0000-0000-000000000001"
FIP = "f1000000-0000-0000-0000-000000000001"
EXT_NET = "e0000000-0000-0000-0000-000000000001"
IMG_OWN = "1a000000-0000-0000-0000-000000000001"
IMG_PUBLIC = "1b000000-0000-0000-0000-000000000001"
IMG_FOREIGN = "1c000000-0000-0000-0000-000000000001"
VOL = "70000000-0000-0000-0000-000000000001"
VOL_B = "70000000-0000-0000-0000-000000000002"
BACKUP = "b0000000-0000-0000-0000-000000000001"
RP = "40000000-0000-0000-0000-000000000001"


def versions(cloud: FakeCloud) -> None:
    """Version documents for endpoint discovery."""
    cloud.mocker.get(
        "https://neutron.example.com/",
        json={
            "versions": [
                {
                    "id": "v2.0",
                    "status": "CURRENT",
                    "links": [{"rel": "self", "href": f"{NEUTRON}/"}],
                }
            ]
        },
    )
    cloud.mocker.get(
        "https://glance.example.com/",
        json={
            "versions": [
                {
                    "id": "v2.16",
                    "status": "CURRENT",
                    "links": [{"rel": "self", "href": f"{GLANCE}/"}],
                }
            ]
        },
    )
    cloud.mocker.get(
        "https://cinder.example.com/",
        json={
            "versions": [
                {
                    "id": "v3.0",
                    "status": "CURRENT",
                    "version": "3.71",
                    "min_version": "3.0",
                    "links": [{"rel": "self", "href": "https://cinder.example.com/v3/"}],
                }
            ]
        },
    )
    cloud.mocker.get(
        "https://cinder.example.com/v3/",
        json={
            "version": {
                "id": "v3.0",
                "status": "CURRENT",
                "version": "3.71",
                "min_version": "3.0",
                "links": [{"rel": "self", "href": "https://cinder.example.com/v3/"}],
            }
        },
    )
    cloud.mocker.get(
        PLACEMENT,
        json={
            "versions": [
                {
                    "id": "v1.0",
                    "status": "CURRENT",
                    "max_version": "1.39",
                    "min_version": "1.0",
                    "links": [{"rel": "self", "href": f"{PLACEMENT}/"}],
                }
            ]
        },
    )
    nova = {
        "version": {
            "id": "v2.1",
            "status": "CURRENT",
            "version": "2.96",
            "min_version": "2.1",
            "links": [{"rel": "self", "href": f"{NOVA}/"}],
        }
    }
    cloud.mocker.get(NOVA, json=nova)
    cloud.mocker.get(f"{NOVA}/", json=nova)


def paged(key: str, items: list[dict[str, Any]]) -> Any:
    """A list response that honours markers like the real API: nothing after the marker."""

    def respond(request: Any, context: Any) -> dict[str, Any]:
        return {key: [] if "marker" in request.qs else items}

    return respond


def app_for(cloud: FakeCloud, max_risk: str = "read", **profile: Any) -> Application:
    policy = profile.pop("policy", {})
    policy = {"read_only": max_risk == "read", "max_risk": max_risk, **policy}
    settings = make_settings(clouds=[{"name": "test", "policy": policy, **profile}])
    versions(cloud)
    return build_application(settings, connection_factory=cloud.connection_factory)


async def call(app: Application, tool: str, args: dict[str, Any]) -> Any:
    return await app.executor.call(app.catalog.specs[tool], args)


def history(cloud: FakeCloud, method: str, contains: str = "") -> list[Any]:
    return [r for r in cloud.mocker.request_history if r.method == method and contains in r.url]


# --------------------------------------------------------------------------- neutron


async def test_port_list_is_pinned_to_project(fake_cloud: FakeCloud) -> None:
    app = app_for(fake_cloud)
    fake_cloud.mocker.get(f"{NEUTRON}/ports", json={"ports": []})
    out = await call(app, "list_ports", {"device_id": "x"})
    assert not out.is_error, out.payload
    query = history(fake_cloud, "GET", "/ports")[-1].qs
    assert query["project_id"] == [PROJECT_A]
    assert query["device_id"] == ["x"]


async def test_network_visibility(fake_cloud: FakeCloud) -> None:
    app = app_for(fake_cloud)
    fake_cloud.mocker.get(f"{NEUTRON}/networks", json={"networks": []})
    await call(app, "list_networks", {})
    assert history(fake_cloud, "GET", "/networks")[-1].qs["project_id"] == [PROJECT_A]
    await call(app, "list_networks", {"visibility": "external"})
    query = history(fake_cloud, "GET", "/networks")[-1].qs
    assert "project_id" not in query
    assert query["router:external"] == ["true"]


async def test_open_ingress_rule_is_flagged_and_confirmed(fake_cloud: FakeCloud) -> None:
    app = app_for(fake_cloud, "high")
    fake_cloud.mocker.get(
        f"{NEUTRON}/security-groups/{SG}",
        json={
            "security_group": {
                "id": SG,
                "name": "web",
                "project_id": PROJECT_A,
                "security_group_rules": [],
            }
        },
    )
    fake_cloud.mocker.get(f"{NEUTRON}/ports", json={"ports": []})
    fake_cloud.mocker.post(
        f"{NEUTRON}/security-group-rules",
        json={"security_group_rule": {"id": "r1", "security_group_id": SG}},
        status_code=201,
    )
    args = {"security_group_id": SG, "protocol": "tcp", "port_range_min": 22, "port_range_max": 22}
    first = await call(app, "create_security_group_rule", args)
    deps = first.payload["preview"]["dependencies"]
    assert deps[0].startswith("WARNING")
    assert "ingress IPv4 tcp port 22 from anywhere" in deps[1]
    assert not history(fake_cloud, "POST", "security-group-rules")
    token = first.payload["confirmation"]["token"]
    done = await call(app, "create_security_group_rule", {**args, "confirmation_token": token})
    assert not done.is_error, done.payload
    body = history(fake_cloud, "POST", "security-group-rules")[0].json()["security_group_rule"]
    assert body["direction"] == "ingress"
    assert body["port_range_min"] == 22


async def test_floating_ip_cannot_target_foreign_port(fake_cloud: FakeCloud) -> None:
    app = app_for(fake_cloud, "high")
    fake_cloud.mocker.get(
        f"{NEUTRON}/floatingips/{FIP}",
        json={
            "floatingip": {"id": FIP, "floating_ip_address": "203.0.113.5", "project_id": PROJECT_A}
        },
    )
    fake_cloud.mocker.get(
        f"{NEUTRON}/ports/{PORT_B}", json={"port": {"id": PORT_B, "project_id": PROJECT_B}}
    )
    out = await call(app, "associate_floating_ip", {"floating_ip_id": FIP, "port_id": PORT_B})
    assert out.payload["error"]["category"] == "scope_denied"
    assert not history(fake_cloud, "PUT")


# --------------------------------------------------------------------------- glance


def image(iid: str, visibility: str, owner: str) -> dict[str, Any]:
    return {
        "id": iid,
        "name": iid[:2],
        "status": "active",
        "visibility": visibility,
        "owner": owner,
        "locations": [{"url": "rbd://secret-pool/x"}],
        "direct_url": "rbd://secret-pool/x",
    }


async def test_images_hide_foreign_private_and_locations(fake_cloud: FakeCloud) -> None:
    app = app_for(fake_cloud)
    fake_cloud.mocker.get(
        f"{GLANCE}/images",
        json=paged(
            "images",
            [
                image(IMG_OWN, "private", PROJECT_A),
                image(IMG_FOREIGN, "private", PROJECT_B),
                image(IMG_PUBLIC, "public", PROJECT_B),
            ],
        ),
    )
    out = await call(app, "list_images", {})
    assert not out.is_error, out.payload
    ids = [i["id"] for i in out.payload["data"]["items"]]
    assert ids == [IMG_OWN, IMG_PUBLIC]
    assert "secret-pool" not in out.text
    fake_cloud.mocker.get(
        f"{GLANCE}/images/{IMG_FOREIGN}", json=image(IMG_FOREIGN, "private", PROJECT_B)
    )
    denied = await call(app, "get_image", {"image_id": IMG_FOREIGN})
    assert denied.payload["error"]["category"] == "scope_denied"


async def test_url_import_is_off_by_default(fake_cloud: FakeCloud) -> None:
    app = app_for(fake_cloud, "medium")
    args = {
        "operation": "image.image.import_from_url",
        "params": {"name": "x", "url": "https://images.example.org/x.qcow2"},
    }
    out = await call(app, "execute_service_operation", args)
    assert out.payload["error"]["category"] == "policy_denied"
    bad = {**args, "params": {"name": "x", "url": "http://169.254.169.254/latest"}}
    out = await call(app, "execute_service_operation", bad)
    assert out.payload["error"]["category"] == "invalid_argument"
    assert not history(fake_cloud, "POST", "/images")


# --------------------------------------------------------------------------- cinder


def volume(vid: str = VOL, **extra: Any) -> dict[str, Any]:
    body = {
        "id": vid,
        "name": "data",
        "status": "in-use",
        "size": 10,
        "os-vol-tenant-attr:tenant_id": PROJECT_A,
        "attachments": [{"server_id": "srv1", "device": "/dev/vdb"}],
    }
    body.update(extra)
    return body


async def test_delete_volume_preview_and_execute(fake_cloud: FakeCloud) -> None:
    app = app_for(fake_cloud, "high")
    fake_cloud.mocker.get(f"{CINDER}/volumes/{VOL}", json={"volume": volume()})
    fake_cloud.mocker.get(
        f"{CINDER}/snapshots/detail", json={"snapshots": [{"id": "s1", "volume_id": VOL}]}
    )
    fake_cloud.mocker.delete(f"{CINDER}/volumes/{VOL}", status_code=202)
    first = await call(app, "delete_volume", {"volume_id": VOL})
    assert not first.is_error, first.payload
    deps = " ".join(first.payload["preview"]["dependencies"])
    assert "srv1" in deps
    assert "1 snapshot(s)" in deps
    assert not history(fake_cloud, "DELETE")
    token = first.payload["confirmation"]["token"]
    done = await call(app, "delete_volume", {"volume_id": VOL, "confirmation_token": token})
    assert not done.is_error, done.payload
    assert done.payload["status"] == "accepted"
    assert len(history(fake_cloud, "DELETE", "/volumes/")) == 1


async def test_volume_argument_checks(fake_cloud: FakeCloud) -> None:
    app = app_for(fake_cloud, "medium")
    two = await call(app, "create_volume", {"size": 1, "image_id": IMG_OWN, "snapshot_id": VOL})
    assert two.payload["error"]["category"] == "invalid_argument"
    fake_cloud.mocker.get(f"{CINDER}/volumes/{VOL}", json={"volume": volume()})
    smaller = await call(app, "extend_volume", {"volume_id": VOL, "new_size": 5})
    assert smaller.payload["error"]["category"] == "invalid_argument"
    assert not history(fake_cloud, "POST", "/action")


async def test_restore_into_existing_volume_warns_overwrite(fake_cloud: FakeCloud) -> None:
    app = app_for(fake_cloud, "high")
    fake_cloud.mocker.get(
        f"{CINDER}/backups/{BACKUP}",
        json={"backup": {"id": BACKUP, "status": "available", "project_id": PROJECT_A}},
    )
    fake_cloud.mocker.get(f"{CINDER}/volumes/{VOL_B}", json={"volume": volume(VOL_B)})
    out = await call(
        app,
        "execute_service_operation",
        {
            "operation": "block-storage.backup.restore",
            "params": {"backup_id": BACKUP, "volume_id": VOL_B},
        },
    )
    assert "ALL DATA" in out.payload["preview"]["dependencies"][0]


# --------------------------------------------------------------------------- quotas, placement


async def test_quotas_report_partial_failure(fake_cloud: FakeCloud) -> None:
    app = app_for(fake_cloud)
    fake_cloud.mocker.get(
        f"{NOVA}/os-quota-sets/{PROJECT_A}/detail",
        json={
            "quota_set": {
                "id": PROJECT_A,
                "cores": {"limit": 20, "in_use": 4, "reserved": 0},
                "instances": {"limit": 10, "in_use": 2, "reserved": 0},
            }
        },
    )
    fake_cloud.mocker.get(
        f"{NEUTRON}/quotas/{PROJECT_A}/details",
        json={"quota": {"networks": {"limit": 10, "used": 1, "reserved": 0}}},
    )
    fake_cloud.mocker.get(
        f"{CINDER}/os-quota-sets/{PROJECT_A}", status_code=403, json={"forbidden": {}}
    )
    out = await call(app, "get_resource_quotas", {})
    assert not out.is_error, out.payload
    data = out.payload["data"]
    assert data["network"]["limits"]["networks"] == 10
    assert data["network"]["usage"]["networks"] == 1
    assert data["block_storage"]["error"].startswith("forbidden")
    assert out.payload["warnings"]


async def test_placement_usage_by_parent(fake_cloud: FakeCloud) -> None:
    app = app_for(fake_cloud)
    fake_cloud.mocker.get(
        f"{PLACEMENT}/resource_providers/{RP}/usages",
        json={"usages": {"VCPU": 4, "MEMORY_MB": 2048}, "resource_provider_generation": 3},
    )
    out = await call(app, "list_resources", {"resource": "placement.usage", "parent_id": RP})
    assert not out.is_error, out.payload
    assert out.payload["data"]["items"] == [
        {"resource_class": "MEMORY_MB", "used": 2048},
        {"resource_class": "VCPU", "used": 4},
    ]


NET = "a0000000-0000-0000-0000-000000000001"
ROUTER = "c0000000-0000-0000-0000-000000000001"
SUBNET_B = "d0000000-0000-0000-0000-000000000002"


async def test_delete_network_preview_lists_ports(fake_cloud: FakeCloud) -> None:
    app = app_for(fake_cloud, "high")
    fake_cloud.mocker.get(
        f"{NEUTRON}/networks/{NET}",
        json={
            "network": {
                "id": NET,
                "name": "app",
                "project_id": PROJECT_A,
                "subnets": ["s1", "s2"],
                "shared": False,
            }
        },
    )
    fake_cloud.mocker.get(
        f"{NEUTRON}/ports",
        json={
            "ports": [
                {"id": "p1", "device_owner": "compute:nova"},
                {"id": "p2", "device_owner": "network:dhcp"},
            ]
        },
    )
    out = await call(
        app,
        "execute_service_operation",
        {"operation": "network.network.delete", "params": {"network_id": NET}},
    )
    deps = out.payload["preview"]["dependencies"]
    assert deps[0].startswith("2 subnet(s)")
    assert "2 port(s)" in deps[1]
    assert any("servers are attached" in d for d in deps)
    assert history(fake_cloud, "GET", "/ports")[-1].qs["network_id"] == [NET]
    assert not history(fake_cloud, "DELETE")


async def test_router_interface_refuses_foreign_subnet(fake_cloud: FakeCloud) -> None:
    app = app_for(fake_cloud, "medium")
    fake_cloud.mocker.get(
        f"{NEUTRON}/routers/{ROUTER}",
        json={"router": {"id": ROUTER, "name": "r", "project_id": PROJECT_A}},
    )
    fake_cloud.mocker.get(
        f"{NEUTRON}/subnets/{SUBNET_B}",
        json={"subnet": {"id": SUBNET_B, "project_id": PROJECT_B}},
    )
    out = await call(
        app,
        "execute_service_operation",
        {
            "operation": "network.router.add_interface",
            "params": {"router_id": ROUTER, "subnet_id": SUBNET_B},
        },
    )
    assert out.payload["error"]["category"] == "scope_denied"
    assert not history(fake_cloud, "PUT")


async def test_capabilities_reflect_new_adapters(fake_cloud: FakeCloud) -> None:
    app = app_for(fake_cloud)
    out = await call(app, "get_service_capabilities", {})
    levels = {s["service_type"]: s["server_support"] for s in out.payload["data"]["services"]}
    assert levels["network"] == "supported"
    assert levels["block-storage"] == "supported"
    assert levels["image"] == "supported"
    assert levels["placement"] == "partial"


SUBNET_A = "d0000000-0000-0000-0000-000000000001"


async def test_router_interface_request(fake_cloud: FakeCloud) -> None:
    """Regression: the SDK takes ``subnet=``; ``subnet_id=`` raised TypeError at runtime."""
    app = app_for(fake_cloud, "medium")
    fake_cloud.mocker.get(
        f"{NEUTRON}/routers/{ROUTER}",
        json={"router": {"id": ROUTER, "name": "r", "project_id": PROJECT_A}},
    )
    fake_cloud.mocker.get(
        f"{NEUTRON}/subnets/{SUBNET_A}",
        json={"subnet": {"id": SUBNET_A, "project_id": PROJECT_A}},
    )
    fake_cloud.mocker.put(
        f"{NEUTRON}/routers/{ROUTER}/add_router_interface",
        json={"id": ROUTER, "subnet_id": SUBNET_A, "port_id": "p"},
    )
    out = await call(
        app,
        "execute_service_operation",
        {
            "operation": "network.router.add_interface",
            "params": {"router_id": ROUTER, "subnet_id": SUBNET_A},
        },
    )
    assert not out.is_error, out.payload
    assert history(fake_cloud, "PUT", "add_router_interface")[0].json() == {"subnet_id": SUBNET_A}
