"""Octavia, Designate, Heat and Swift tools against mocked API responses."""

from __future__ import annotations

from typing import Any

import pytest

from openstack_mcp.services.orchestration import parse_template
from tests.conftest import PROJECT_A, PROJECT_B, SERVICES, FakeCloud
from tests.unit.test_service_tools import NEUTRON, app_for, call, history, paged

pytestmark = pytest.mark.anyio

OCTAVIA = "https://octavia.example.com/v2.0"
DESIGNATE = "https://designate.example.com/v2"
HEAT = SERVICES["orchestration"]
SWIFT = SERVICES["object-store"]

LB = "1b000000-0000-0000-0000-0000000000a1"
LISTENER = "1b000000-0000-0000-0000-0000000000a2"
POOL = "1b000000-0000-0000-0000-0000000000a3"
NET_EXT = "e0000000-0000-0000-0000-0000000000e1"
NET_B = "e0000000-0000-0000-0000-0000000000e2"
ZONE = "20000000-0000-0000-0000-000000000001"
RS = "21000000-0000-0000-0000-000000000001"
STACK = "30000000-0000-0000-0000-000000000001"


def extended_versions(cloud: FakeCloud) -> None:
    for root, href in (
        ("https://octavia.example.com/", f"{OCTAVIA}/"),
        ("https://designate.example.com/", f"{DESIGNATE}/"),
    ):
        cloud.mocker.get(
            root,
            json={
                "versions": [
                    {"id": "v2.0", "status": "CURRENT", "links": [{"rel": "self", "href": href}]}
                ]
            },
        )


def app(cloud: FakeCloud, max_risk: str = "read") -> Any:
    application = app_for(cloud, max_risk)
    extended_versions(cloud)
    return application


def lb(project: str = PROJECT_A, **extra: Any) -> dict[str, Any]:
    return {
        "id": LB,
        "name": "web",
        "project_id": project,
        "provisioning_status": "ACTIVE",
        "operating_status": "ONLINE",
        "vip_address": "203.0.113.10",
        "vip_port_id": "9a000000-0000-0000-0000-0000000000f1",
        "listeners": [{"id": LISTENER}],
        "pools": [{"id": POOL}],
        **extra,
    }


# --------------------------------------------------------------------------- octavia


async def test_load_balancer_list_is_pinned_to_project(fake_cloud: FakeCloud) -> None:
    application = app(fake_cloud)
    fake_cloud.mocker.get(f"{OCTAVIA}/lbaas/loadbalancers", json=paged("loadbalancers", [lb()]))
    out = await call(application, "list_load_balancers", {})
    assert not out.is_error, out.payload
    assert out.payload["data"]["items"][0]["listener_ids"] == [LISTENER]
    assert history(fake_cloud, "GET", "lbaas/loadbalancers")[0].qs["project_id"] == [PROJECT_A]


async def test_delete_load_balancer_preview(fake_cloud: FakeCloud) -> None:
    application = app(fake_cloud, "high")
    fake_cloud.mocker.get(f"{OCTAVIA}/lbaas/loadbalancers/{LB}", json={"loadbalancer": lb()})
    fake_cloud.mocker.get(
        f"{NEUTRON}/floatingips", json={"floatingips": [{"id": "f", "port_id": "p"}]}
    )
    params = {"load_balancer_id": LB, "cascade": True}
    out = await call(
        application,
        "execute_service_operation",
        {"operation": "load-balancer.load_balancer.delete", "params": params},
    )
    assert out.payload["status"] == "preview", out.payload
    deps = out.payload["preview"]["dependencies"]
    assert "1 listener(s), 1 pool(s)" in deps
    assert any("floating IP" in d for d in deps)
    assert any(d.startswith("cascade") for d in deps)
    assert not history(fake_cloud, "DELETE")


async def test_foreign_load_balancer_is_refused_before_preview(fake_cloud: FakeCloud) -> None:
    application = app(fake_cloud, "high")
    fake_cloud.mocker.get(
        f"{OCTAVIA}/lbaas/loadbalancers/{LB}", json={"loadbalancer": lb(PROJECT_B)}
    )
    out = await call(
        application,
        "execute_service_operation",
        {"operation": "load-balancer.load_balancer.delete", "params": {"load_balancer_id": LB}},
    )
    assert out.payload["error"]["category"] == "scope_denied"


async def test_vip_on_foreign_private_network_is_refused(fake_cloud: FakeCloud) -> None:
    application = app(fake_cloud, "medium")
    for nid, project, external in ((NET_B, PROJECT_B, False), (NET_EXT, PROJECT_B, True)):
        fake_cloud.mocker.get(
            f"{NEUTRON}/networks/{nid}",
            json={
                "network": {
                    "id": nid,
                    "project_id": project,
                    "shared": False,
                    "router:external": external,
                }
            },
        )
    fake_cloud.mocker.post(
        f"{OCTAVIA}/lbaas/loadbalancers",
        json={"loadbalancer": lb(provisioning_status="PENDING_CREATE")},
    )
    op = "load-balancer.load_balancer.create"
    denied = await call(
        application,
        "execute_service_operation",
        {"operation": op, "params": {"vip_network_id": NET_B}},
    )
    assert denied.payload["error"]["category"] == "scope_denied"
    ok = await call(
        application,
        "execute_service_operation",
        {"operation": op, "params": {"vip_network_id": NET_EXT, "name": "web"}},
    )
    assert ok.payload["status"] == "accepted", ok.payload
    assert ok.payload["data"]["final"] is False
    body = history(fake_cloud, "POST", "lbaas/loadbalancers")[0].json()
    assert body == {"loadbalancer": {"vip_network_id": NET_EXT, "name": "web"}}


async def test_listener_cidrs_are_validated(fake_cloud: FakeCloud) -> None:
    application = app(fake_cloud, "high")
    out = await call(
        application,
        "execute_service_operation",
        {
            "operation": "load-balancer.listener.create",
            "params": {
                "load_balancer_id": LB,
                "protocol": "HTTP",
                "protocol_port": 80,
                "allowed_cidrs": ["not-a-cidr"],
            },
        },
    )
    assert out.payload["error"]["category"] == "invalid_argument"


# --------------------------------------------------------------------------- designate


def zone(project: str = PROJECT_A) -> dict[str, Any]:
    return {"id": ZONE, "name": "example.org.", "project_id": project, "status": "ACTIVE"}


def recordset(**extra: Any) -> dict[str, Any]:
    return {
        "id": RS,
        "zone_id": ZONE,
        "name": "www.example.org.",
        "type": "A",
        "records": ["192.0.2.1"],
        "ttl": 300,
        "project_id": PROJECT_A,
        "status": "ACTIVE",
        **extra,
    }


async def test_record_outside_zone_is_refused(fake_cloud: FakeCloud) -> None:
    application = app(fake_cloud, "medium")
    fake_cloud.mocker.get(f"{DESIGNATE}/zones/{ZONE}", json=zone())
    out = await call(
        application,
        "execute_service_operation",
        {
            "operation": "dns.recordset.create",
            "params": {
                "zone_id": ZONE,
                "name": "www.example.com.",
                "type": "A",
                "records": ["192.0.2.1"],
            },
        },
    )
    assert out.payload["error"]["category"] == "invalid_argument"
    assert "not inside zone" in out.payload["error"]["message"]
    assert not history(fake_cloud, "POST", "recordsets")


async def test_record_update_preview_shows_old_and_new(fake_cloud: FakeCloud) -> None:
    application = app(fake_cloud, "high")
    fake_cloud.mocker.get(f"{DESIGNATE}/zones/{ZONE}", json=zone())
    fake_cloud.mocker.get(f"{DESIGNATE}/zones/{ZONE}/recordsets/{RS}", json=recordset())
    out = await call(
        application,
        "execute_service_operation",
        {
            "operation": "dns.recordset.update",
            "params": {"zone_id": ZONE, "recordset_id": RS, "records": ["198.51.100.7"]},
        },
    )
    assert out.payload["status"] == "preview", out.payload
    deps = out.payload["preview"]["dependencies"]
    assert "current: www.example.org. A -> 192.0.2.1 (TTL 300)" in deps
    assert "new: 198.51.100.7" in deps


async def test_recordsets_of_foreign_zone_are_refused(fake_cloud: FakeCloud) -> None:
    application = app(fake_cloud)
    fake_cloud.mocker.get(f"{DESIGNATE}/zones/{ZONE}", json=zone(PROJECT_B))
    out = await call(application, "list_dns_recordsets", {"zone_id": ZONE})
    assert out.payload["error"]["category"] == "scope_denied"
    assert not history(fake_cloud, "GET", "/recordsets")


# --------------------------------------------------------------------------- heat


def stack(**extra: Any) -> dict[str, Any]:
    return {
        "id": STACK,
        "stack_name": "app",
        "stack_status": "CREATE_COMPLETE",
        "parameters": {"db_password": "hunter2"},
        "outputs": [{"output_key": "admin_pass", "output_value": "s3cret"}],
        "template_description": "demo",
        **extra,
    }


async def test_stack_never_returns_parameters_or_outputs(fake_cloud: FakeCloud) -> None:
    application = app(fake_cloud)
    fake_cloud.mocker.get(f"{HEAT}/stacks/{STACK}", json={"stack": stack()})
    out = await call(application, "get_stack", {"stack_id": STACK})
    assert not out.is_error, out.payload
    assert out.payload["data"]["status"] == "CREATE_COMPLETE"
    assert "hunter2" not in out.text
    assert "s3cret" not in out.text
    assert history(fake_cloud, "GET", f"stacks/{STACK}")[0].qs.get("resolve_outputs") == [
        "false"
    ]  # lower-cased by requests-mock


@pytest.mark.parametrize(
    ("template", "message"),
    [
        (
            "heat_template_version: 2021-04-16\nresources:\n  a:\n    type: https://x/t.yaml\n",
            "URLs",
        ),
        ("heat_template_version: 2021-04-16\nresources:\n  a:\n    type: nested.yaml\n", "nested"),
        (
            "heat_template_version: 2021-04-16\nresources:\n  a:\n    type: OS::Heat::Value\n"
            "    properties:\n      value: {get_file: /etc/passwd}\n",
            "get_file",
        ),
        ("resources: {}\n", "heat_template_version"),
        ("[unclosed", "not valid YAML"),
    ],
)
def test_template_screening(template: str, message: str) -> None:
    with pytest.raises(ValueError, match=message):
        parse_template(template)


def test_template_version_stays_a_string() -> None:
    """Regression: plain safe_load made the version a date, which cannot be sent as JSON."""
    data = parse_template("heat_template_version: 2021-04-16\nresources: {}\n")
    assert data["heat_template_version"] == "2021-04-16"


async def test_create_stack_preview_validates_and_lists_resources(fake_cloud: FakeCloud) -> None:
    application = app(fake_cloud, "high")
    fake_cloud.mocker.post(f"{HEAT}/validate", json={"Parameters": {}})
    template = (
        "heat_template_version: 2021-04-16\n"
        "resources:\n"
        "  a: {type: OS::Nova::Server}\n"
        "  b: {type: OS::Nova::Server}\n"
        "  c: {type: OS::Cinder::Volume}\n"
    )
    out = await call(
        application,
        "execute_service_operation",
        {
            "operation": "orchestration.stack.create",
            "params": {"name": "app", "template": template},
        },
    )
    assert out.payload["status"] == "preview", out.payload
    deps = out.payload["preview"]["dependencies"]
    assert "creates 2 x OS::Nova::Server" in deps
    assert "creates 1 x OS::Cinder::Volume" in deps
    assert len(history(fake_cloud, "POST", "/validate")) == 1
    assert not history(fake_cloud, "POST", "/stacks")


# --------------------------------------------------------------------------- swift


@pytest.mark.parametrize("name", ["../etc", "a/../b", "/abs", "a%2F..", "a?b", "a#b", "x\ny"])
async def test_unsafe_object_names_are_refused(fake_cloud: FakeCloud, name: str) -> None:
    application = app(fake_cloud, "high")
    out = await call(
        application,
        "execute_service_operation",
        {"operation": "object-store.object.delete", "params": {"container": "c", "object": name}},
    )
    assert out.payload["error"]["category"] == "invalid_argument", name
    assert not history(fake_cloud, "DELETE")


async def test_objects_list_metadata_only(fake_cloud: FakeCloud) -> None:
    application = app(fake_cloud)
    objects = [
        {
            "name": "logs/a.gz",
            "bytes": 12,
            "hash": "abc",
            "content_type": "application/gzip",
            "last_modified": "2026-12-01T00:00:00",
        },
        {"subdir": "logs/2026/"},
    ]
    fake_cloud.mocker.get(
        f"{SWIFT}/backups",
        json=lambda r, c: [] if "marker" in r.qs else objects,
    )
    out = await call(
        application, "list_objects", {"container": "backups", "prefix": "logs/", "delimiter": "/"}
    )
    assert not out.is_error, out.payload
    first = out.payload["data"]["items"][0]
    assert first == {
        "name": "logs/a.gz",
        "size": 12,
        "content_type": "application/gzip",
        "etag": "abc",
        "last_modified": "2026-12-01T00:00:00",
        "subdir": None,
    }
    assert not history(fake_cloud, "GET", "logs/a.gz")


async def test_container_delete_preview_counts_objects(fake_cloud: FakeCloud) -> None:
    application = app(fake_cloud, "high")
    fake_cloud.mocker.head(
        f"{SWIFT}/backups",
        headers={
            "X-Container-Object-Count": "3",
            "X-Container-Bytes-Used": "4096",
            "X-Container-Read": ".r:*",
        },
    )
    out = await call(
        application,
        "execute_service_operation",
        {"operation": "object-store.container.delete", "params": {"container": "backups"}},
    )
    assert out.payload["status"] == "preview", out.payload
    deps = out.payload["preview"]["dependencies"]
    assert "3 object(s), 4096 bytes" in deps
    assert any("refuses" in d for d in deps)
    got = await call(
        application, "get_resource", {"resource": "object-store.container", "id": "backups"}
    )
    assert got.payload["data"]["item"]["read_acl"] == ".r:*"
