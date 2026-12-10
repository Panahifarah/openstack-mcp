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

    cloud.mocker.get(
        "https://barbican.example.com/",
        json={
            "versions": {
                "values": [
                    {
                        "id": "v1",
                        "status": "stable",
                        "min_version": "1.0",
                        "max_version": "1.1",
                        "links": [{"rel": "self", "href": "https://barbican.example.com/v1/"}],
                    }
                ]
            }
        },
    )
    ironic = {
        "id": "v1",
        "status": "CURRENT",
        "version": "1.109",
        "min_version": "1.1",
        "links": [{"rel": "self", "href": "https://ironic.example.com/v1/"}],
    }
    cloud.mocker.get("https://ironic.example.com/", json={"versions": [ironic]})
    cloud.mocker.get("https://ironic.example.com/v1/", json={"version": ironic})
    manila = {
        "id": "v2.0",
        "status": "CURRENT",
        "version": "2.84",
        "min_version": "2.0",
        "links": [{"rel": "self", "href": "https://manila.example.com/v2/"}],
    }
    cloud.mocker.get("https://manila.example.com/", json={"versions": [manila]})
    cloud.mocker.get("https://manila.example.com/v2/", json={"versions": [manila]})
    cloud.mocker.get("https://manila.example.com/v2", json={"versions": [manila]})
    magnum = {
        "id": "v1",
        "status": "CURRENT",
        "max_version": "1.11",
        "min_version": "1.1",
        "links": [{"rel": "self", "href": "https://magnum.example.com/v1/"}],
    }
    cloud.mocker.get("https://magnum.example.com/", json={"versions": [magnum]})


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


# --------------------------------------------------------------------------- barbican

BARBICAN = "https://barbican.example.com/v1"
MANILA = SERVICES["shared-file-system"]
IRONIC = "https://ironic.example.com/v1"
MAGNUM = SERVICES["container-infrastructure-management"]
SECRET = "5ec00000-0000-0000-0000-000000000001"
SHARE = "5a000000-0000-0000-0000-000000000001"
SHARE_B = "5a000000-0000-0000-0000-000000000002"
RULE = "a1000000-0000-0000-0000-000000000001"
NODE = "b1000000-0000-0000-0000-000000000001"
CLUSTER = "c1000000-0000-0000-0000-000000000001"
TEMPLATE = "c2000000-0000-0000-0000-000000000001"


def secret_body() -> dict[str, Any]:
    return {
        "secret_ref": f"{BARBICAN}/secrets/{SECRET}",
        "name": "db-key",
        "status": "ACTIVE",
        "secret_type": "symmetric",
        "content_types": {"default": "application/octet-stream"},
        "consumers": [{"service": "octavia", "resource_type": "listener", "resource_id": "x"}],
    }


async def test_secret_payload_is_never_requested(fake_cloud: FakeCloud) -> None:
    application = app(fake_cloud)
    fake_cloud.mocker.get(f"{BARBICAN}/secrets/{SECRET}", json=secret_body())
    fake_cloud.mocker.get(f"{BARBICAN}/secrets/{SECRET}/payload", text="TOP-SECRET")
    out = await call(application, "get_resource", {"resource": "key-manager.secret", "id": SECRET})
    assert not out.is_error, out.payload
    item = out.payload["data"]["item"]
    assert item["id"] == SECRET
    assert item["consumer_count"] == 1
    assert "barbican.example.com" not in out.text
    assert not history(fake_cloud, "GET", "/payload")


async def test_secret_delete_warns_about_consumers(fake_cloud: FakeCloud) -> None:
    application = app(fake_cloud, "high")
    fake_cloud.mocker.get(f"{BARBICAN}/secrets/{SECRET}", json=secret_body())
    fake_cloud.mocker.get(
        f"{BARBICAN}/secrets/{SECRET}/consumers",
        json={"consumers": [{"service": "octavia"}], "total": 1},
    )
    out = await call(
        application,
        "execute_service_operation",
        {"operation": "key-manager.secret.delete", "params": {"secret_id": SECRET}},
    )
    assert out.payload["status"] == "preview", out.payload
    assert any(d.startswith("WARNING") for d in out.payload["preview"]["dependencies"])
    assert not history(fake_cloud, "GET", "/payload")


# --------------------------------------------------------------------------- manila


def share(sid: str = SHARE, project: str = PROJECT_A, **extra: Any) -> dict[str, Any]:
    return {
        "id": sid,
        "name": "data",
        "status": "available",
        "size": 10,
        "share_proto": "NFS",
        "project_id": project,
        **extra,
    }


async def test_access_rules_never_return_keys(fake_cloud: FakeCloud) -> None:
    application = app(fake_cloud)
    fake_cloud.mocker.get(f"{MANILA}/shares/{SHARE}", json={"share": share()})
    fake_cloud.mocker.get(
        f"{MANILA}/share-access-rules",
        json={
            "access_list": [
                {
                    "id": RULE,
                    "access_type": "cephx",
                    "access_to": "alice",
                    "access_level": "rw",
                    "access_key": "fake-cephx-key-marker",
                    "state": "active",
                }
            ]
        },
    )
    out = await call(
        application,
        "list_resources",
        {"resource": "shared-file-system.access_rule", "parent_id": SHARE},
    )
    assert not out.is_error, out.payload
    assert out.payload["data"]["items"][0]["access_to"] == "alice"
    assert "fake-cephx-key-marker" not in out.text


async def test_grant_to_everyone_is_flagged(fake_cloud: FakeCloud) -> None:
    application = app(fake_cloud, "high")
    fake_cloud.mocker.get(f"{MANILA}/shares/{SHARE}", json={"share": share()})
    fake_cloud.mocker.get(f"{MANILA}/share-access-rules", json={"access_list": []})
    out = await call(
        application,
        "execute_service_operation",
        {
            "operation": "shared-file-system.access_rule.create",
            "params": {
                "share_id": SHARE,
                "access_type": "ip",
                "access_to": "0.0.0.0/0",
                "access_level": "rw",
            },
        },
    )
    assert out.payload["status"] == "preview", out.payload
    deps = out.payload["preview"]["dependencies"]
    assert deps[0].startswith("WARNING: 0.0.0.0/0")
    assert any(d.startswith("read-write") for d in deps)
    assert not history(fake_cloud, "POST", "/action")


async def test_share_delete_counts_only_its_snapshots(fake_cloud: FakeCloud) -> None:
    application = app(fake_cloud, "high")
    fake_cloud.mocker.get(f"{MANILA}/shares/{SHARE}", json={"share": share()})
    fake_cloud.mocker.get(f"{MANILA}/share-access-rules", json={"access_list": []})
    fake_cloud.mocker.get(
        f"{MANILA}/snapshots/detail",
        json={
            "snapshots": [
                {"id": "s1", "share_id": SHARE, "status": "available"},
                {"id": "s2", "share_id": SHARE_B, "status": "available"},
                {"id": "s3", "share_id": SHARE_B, "status": "available"},
            ]
        },
    )
    out = await call(
        application,
        "execute_service_operation",
        {"operation": "shared-file-system.share.delete", "params": {"share_id": SHARE}},
    )
    assert out.payload["status"] == "preview", out.payload
    deps = out.payload["preview"]["dependencies"]
    assert any(d.startswith("1 snapshot(s)") for d in deps), deps


async def test_share_cannot_shrink(fake_cloud: FakeCloud) -> None:
    application = app(fake_cloud, "medium")
    fake_cloud.mocker.get(f"{MANILA}/shares/{SHARE}", json={"share": share()})
    out = await call(
        application,
        "execute_service_operation",
        {
            "operation": "shared-file-system.share.extend",
            "params": {"share_id": SHARE, "new_size": 5},
        },
    )
    assert out.payload["error"]["category"] == "invalid_argument"
    assert not history(fake_cloud, "POST", "/action")


# --------------------------------------------------------------------------- ironic


def node(**extra: Any) -> dict[str, Any]:
    return {
        "uuid": NODE,
        "name": "bm-1",
        "power_state": "power on",
        "provision_state": "active",
        "maintenance": False,
        "instance_uuid": "d0000000-0000-0000-0000-000000000009",
        **extra,
    }


async def test_node_reads_request_only_safe_fields(fake_cloud: FakeCloud) -> None:
    application = app(fake_cloud)
    leaky = node(driver_info={"ipmi_password": "hunter2"}, instance_info={"configdrive": "x"})
    fake_cloud.mocker.get(f"{IRONIC}/nodes", json=paged("nodes", [leaky]))
    fake_cloud.mocker.get(f"{IRONIC}/nodes/{NODE}", json=leaky)
    listed = await call(application, "list_baremetal_nodes", {})
    got = await call(application, "get_baremetal_node", {"node_id": NODE})
    for out in (listed, got):
        assert not out.is_error, out.payload
        assert "hunter2" not in out.text
        assert "configdrive" not in out.text
    for request in history(fake_cloud, "GET", "/nodes"):
        fields = request.qs["fields"][0].split(",")
        assert "driver_info" not in fields
        assert "instance_info" not in fields
        assert "uuid" in fields


async def test_power_off_preview_names_the_instance(fake_cloud: FakeCloud) -> None:
    application = app(fake_cloud, "high")
    fake_cloud.mocker.get(f"{IRONIC}/nodes/{NODE}", json=node())
    out = await call(
        application,
        "execute_service_operation",
        {
            "operation": "baremetal.node.set_power_state",
            "params": {"node_id": NODE, "target": "power off"},
        },
    )
    assert out.payload["status"] == "preview", out.payload
    assert out.payload["preview"]["dependencies"][0].startswith("WARNING: instance")
    assert not history(fake_cloud, "PUT")


# --------------------------------------------------------------------------- magnum


async def test_cluster_template_hides_proxy_settings(fake_cloud: FakeCloud) -> None:
    application = app(fake_cloud)
    fake_cloud.mocker.get(
        f"{MAGNUM}/clustertemplates/{TEMPLATE}",
        json={
            "uuid": TEMPLATE,
            "name": "k8s",
            "coe": "kubernetes",
            "http_proxy": "http://user:pass@proxy:3128",
            "https_proxy": "http://user:pass@proxy:3128",
        },
    )
    out = await call(
        application,
        "get_resource",
        {"resource": "container-infrastructure-management.cluster_template", "id": TEMPLATE},
    )
    assert not out.is_error, out.payload
    assert out.payload["data"]["item"]["coe"] == "kubernetes"
    assert "user:pass" not in out.text


async def test_cluster_shrink_is_flagged(fake_cloud: FakeCloud) -> None:
    application = app(fake_cloud, "high")
    fake_cloud.mocker.get(
        f"{MAGNUM}/clusters/{CLUSTER}",
        json={
            "uuid": CLUSTER,
            "name": "prod",
            "status": "CREATE_COMPLETE",
            "master_count": 3,
            "node_count": 5,
            "project_id": PROJECT_A,
        },
    )
    out = await call(
        application,
        "execute_service_operation",
        {
            "operation": "container-infrastructure-management.cluster.resize",
            "params": {"cluster_id": CLUSTER, "node_count": 2},
        },
    )
    assert out.payload["status"] == "preview", out.payload
    assert out.payload["preview"]["dependencies"][0].startswith("WARNING: removes 3 worker")


async def test_secret_delete_on_barbican_without_consumer_api(fake_cloud: FakeCloud) -> None:
    """Barbican before microversion 1.1 cannot list consumers: warn instead of failing."""
    application = app(fake_cloud, "high")
    fake_cloud.mocker.get(
        "https://barbican.example.com/",
        json={
            "versions": {
                "values": [
                    {
                        "id": "v1",
                        "status": "stable",
                        "links": [{"rel": "self", "href": f"{BARBICAN}/"}],
                    }
                ]
            }
        },
    )
    fake_cloud.mocker.get(f"{BARBICAN}/secrets/{SECRET}", json=secret_body())
    out = await call(
        application,
        "execute_service_operation",
        {"operation": "key-manager.secret.delete", "params": {"secret_id": SECRET}},
    )
    assert out.payload["status"] == "preview", out.payload
    assert out.payload["preview"]["dependencies"][0].startswith("WARNING: this Barbican cannot")


# ---------------------------------------------------------- trove, mistral, zaqar, masakari

TROVE = SERVICES["database"]
MISTRAL = SERVICES["workflow"]
ZAQAR = SERVICES["message"]
MASAKARI = SERVICES["instance-ha"]
DB_INSTANCE = "d8000000-0000-0000-0000-000000000001"


async def test_database_users_never_return_passwords(fake_cloud: FakeCloud) -> None:
    application = app(fake_cloud)
    instance = {"instance": {"id": DB_INSTANCE, "name": "db1", "status": "ACTIVE"}}
    fake_cloud.mocker.get(f"{TROVE}/instances/{DB_INSTANCE}", json=instance)
    fake_cloud.mocker.get(
        f"{TROVE}/instances/{DB_INSTANCE}/users",
        json=paged(
            "users", [{"name": "app", "password": "pa55w0rd", "databases": [{"name": "db"}]}]
        ),
    )
    out = await call(
        application, "list_resources", {"resource": "database.user", "parent_id": DB_INSTANCE}
    )
    assert not out.is_error, out.payload
    assert out.payload["data"]["items"] == [{"name": "app", "databases": ["db"]}]
    assert "pa55w0rd" not in out.text


async def test_database_delete_preview_counts_databases(fake_cloud: FakeCloud) -> None:
    application = app(fake_cloud, "high")
    fake_cloud.mocker.get(
        f"{TROVE}/instances/{DB_INSTANCE}",
        json={"instance": {"id": DB_INSTANCE, "name": "pg", "status": "ACTIVE"}},
    )
    fake_cloud.mocker.get(
        f"{TROVE}/instances/{DB_INSTANCE}/databases",
        json=paged("databases", [{"name": "a"}, {"name": "b"}]),
    )
    out = await call(
        application,
        "execute_service_operation",
        {"operation": "database.instance.delete", "params": {"instance_id": DB_INSTANCE}},
    )
    assert out.payload["status"] == "preview", out.payload
    assert "2 database(s) are deleted with it" in out.payload["preview"]["dependencies"]


async def test_workflow_executions_hide_inputs_and_outputs(fake_cloud: FakeCloud) -> None:
    application = app(fake_cloud)
    fake_cloud.mocker.get(
        f"{MISTRAL}/executions",
        json=paged(
            "executions",
            [
                {
                    "id": "e1",
                    "workflow_name": "backup",
                    "state": "ERROR",
                    "state_info": "task failed",
                    "input": '{"db_password": "hunter2"}',
                    "output": '{"token": "abc123"}',
                    "params": '{"env": {"secret": "s"}}',
                }
            ],
        ),
    )
    out = await call(application, "list_workflow_executions", {})
    assert not out.is_error, out.payload
    item = out.payload["data"]["items"][0]
    assert item["workflow_name"] == "backup"
    for leaked in ("hunter2", "abc123", '"secret"'):
        assert leaked not in out.text


async def test_queue_subscriptions_show_only_the_scheme(fake_cloud: FakeCloud) -> None:
    application = app(fake_cloud)
    fake_cloud.mocker.get(
        f"{ZAQAR}/queues/jobs/subscriptions",
        json=paged(
            "subscriptions",
            [
                {
                    "id": "s1",
                    "subscriber": "https://hooks.example.org/x?token=T0K3N",
                    "options": {"auth": "Basic dXNlcjpwYXNz"},
                    "ttl": 3600,
                    "source": "jobs",
                }
            ],
        ),
    )
    out = await call(
        application, "list_resources", {"resource": "message.subscription", "parent_id": "jobs"}
    )
    assert not out.is_error, out.payload
    assert out.payload["data"]["items"][0]["subscriber_scheme"] == "https"
    assert "T0K3N" not in out.text
    assert "dXNlcjpwYXNz" not in out.text


async def test_ha_notifications_hide_payload(fake_cloud: FakeCloud) -> None:
    application = app(fake_cloud)
    fake_cloud.mocker.get(
        f"{MASAKARI}/notifications",
        json=paged(
            "notifications",
            [
                {
                    "id": 7,
                    "notification_uuid": "n1",
                    "type": "COMPUTE_HOST",
                    "status": "finished",
                    "hostname": "cmp-1",
                    "payload": {"host_status": "NORMAL", "internal": "detail-xyz"},
                }
            ],
        ),
    )
    out = await call(application, "list_ha_notifications", {})
    assert not out.is_error, out.payload
    item = out.payload["data"]["items"][0]
    assert item["status"] == "finished"
    assert item["id"] == "n1"  # the UUID the API uses, not the internal integer
    assert "detail-xyz" not in out.text


def db_instance(owner: str | None) -> dict[str, Any]:
    body: dict[str, Any] = {"id": DB_INSTANCE, "name": "db1", "status": "ACTIVE"}
    if owner is not None:
        body["tenant_id"] = owner  # Trove adds it for admin callers only
    return {"instance": body}


async def test_database_instance_of_another_project_is_refused(fake_cloud: FakeCloud) -> None:
    application = app(fake_cloud, "high")
    fake_cloud.mocker.get(f"{TROVE}/instances/{DB_INSTANCE}", json=db_instance(PROJECT_B))
    shown = await call(
        application, "get_resource", {"resource": "database.instance", "id": DB_INSTANCE}
    )
    assert shown.payload["error"]["category"] == "scope_denied", shown.payload
    for child in ("database.database", "database.user"):
        listed = await call(
            application, "list_resources", {"resource": child, "parent_id": DB_INSTANCE}
        )
        assert listed.payload["error"]["category"] == "scope_denied", (child, listed.payload)
    args = {"operation": "database.instance.delete", "params": {"instance_id": DB_INSTANCE}}
    deleted = await call(application, "execute_service_operation", args)
    assert deleted.payload["error"]["category"] == "scope_denied", deleted.payload
    assert not history(fake_cloud, "DELETE")
    assert not [
        r for r in fake_cloud.mocker.request_history if r.path.endswith(("/databases", "/users"))
    ]


async def test_database_instance_of_own_project_is_shown(fake_cloud: FakeCloud) -> None:
    application = app(fake_cloud)
    fake_cloud.mocker.get(f"{TROVE}/instances/{DB_INSTANCE}", json=db_instance(PROJECT_A))
    shown = await call(
        application, "get_resource", {"resource": "database.instance", "id": DB_INSTANCE}
    )
    assert not shown.is_error, shown.payload
    assert shown.payload["data"]["item"]["name"] == "db1"


EXECUTION = "e0e00000-0000-0000-0000-000000000001"


def execution(owner: str, ident: str = EXECUTION, name: str = "backup") -> dict[str, Any]:
    return {"id": ident, "workflow_name": name, "state": "SUCCESS", "project_id": owner}


async def test_workflow_execution_of_another_project_is_refused(fake_cloud: FakeCloud) -> None:
    application = app(fake_cloud)
    fake_cloud.mocker.get(f"{MISTRAL}/executions/{EXECUTION}", json=execution(PROJECT_B))
    out = await call(
        application, "get_resource", {"resource": "workflow.execution", "id": EXECUTION}
    )
    assert out.payload["error"]["category"] == "scope_denied", out.payload


async def test_workflow_execution_list_drops_other_projects(fake_cloud: FakeCloud) -> None:
    application = app(fake_cloud)
    other = "e0e00000-0000-0000-0000-000000000002"
    rows = [execution(PROJECT_A), execution(PROJECT_B, other, "theirs")]
    fake_cloud.mocker.get(f"{MISTRAL}/executions", json=paged("executions", rows))
    out = await call(application, "list_workflow_executions", {})
    assert not out.is_error, out.payload
    assert [i["workflow_name"] for i in out.payload["data"]["items"]] == ["backup"]
    assert "theirs" not in out.text


async def test_object_get_reads_from_its_container(fake_cloud: FakeCloud) -> None:
    application = app(fake_cloud)
    fake_cloud.mocker.head(
        f"{SWIFT}/backups/a.gz",
        headers={"Content-Length": "12", "Content-Type": "application/gzip", "Etag": "abc"},
    )
    args = {"resource": "object-store.object", "id": "a.gz", "parent_id": "backups"}
    out = await call(application, "get_resource", args)
    assert not out.is_error, out.payload
    assert out.payload["data"]["item"]["content_type"] == "application/gzip"
    assert history(fake_cloud, "HEAD", "/backups/a.gz")


async def test_object_delete_preview_names_the_object(fake_cloud: FakeCloud) -> None:
    application = app(fake_cloud, "high")
    fake_cloud.mocker.head(f"{SWIFT}/backups/a.gz", headers={"Content-Length": "12"})
    out = await call(
        application,
        "execute_service_operation",
        {
            "operation": "object-store.object.delete",
            "params": {"container": "backups", "object": "a.gz"},
        },
    )
    assert out.payload["status"] == "preview", out.payload
    target = out.payload["preview"]["targets"][0]
    assert target["id"] == "backups/a.gz"
    assert target["name"] == "a.gz"
    assert not history(fake_cloud, "DELETE")
