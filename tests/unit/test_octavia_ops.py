"""Octavia operations: waiting for the load balancer, ownership of parents and children."""

from __future__ import annotations

from typing import Any

import pytest

from openstack_mcp.services import base
from tests.conftest import PROJECT_B, FakeCloud
from tests.unit.test_extended_tools import LB, LISTENER, OCTAVIA, POOL, app, lb
from tests.unit.test_service_tools import NEUTRON, call, history

pytestmark = pytest.mark.anyio

MEMBER = "1b000000-0000-0000-0000-0000000000a4"
MONITOR = "1b000000-0000-0000-0000-0000000000a5"
LB_URL = f"{OCTAVIA}/lbaas/loadbalancers/{LB}"


@pytest.fixture(autouse=True)
def no_sleep(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(base.time, "sleep", lambda s: None)


def status(value: str) -> dict[str, Any]:
    return {"json": {"loadbalancer": lb(provisioning_status=value)}}


def pool(project: str | None = None) -> dict[str, Any]:
    body = {"id": POOL, "name": "web", "loadbalancers": [{"id": LB}], "listeners": []}
    return {"pool": {**body, "project_id": project or lb()["project_id"]}}


def member(project: str | None = None) -> dict[str, Any]:
    body = {"id": MEMBER, "address": "192.0.2.10", "protocol_port": 80, "name": ""}
    return {"member": {**body, "project_id": project or lb()["project_id"]}}


async def run(application: Any, operation: str, params: dict[str, Any]) -> Any:
    """Preview, then confirm with the token when the operation asks for one."""
    args = {"operation": operation, "params": params}
    out = await call(application, "execute_service_operation", args)
    if out.payload.get("status") != "preview":
        return out
    token = out.payload["confirmation"]["token"]
    return await call(
        application, "execute_service_operation", {**args, "confirmation_token": token}
    )


def mock_listener_create(cloud: FakeCloud, after: list[dict[str, Any]]) -> None:
    # preview target, execution target, then the polls after the POST
    cloud.mocker.get(LB_URL, [status("ACTIVE"), status("ACTIVE"), *after])
    listener = {"id": LISTENER, "name": "http", "provisioning_status": "PENDING_CREATE"}
    cloud.mocker.post(f"{OCTAVIA}/lbaas/listeners", status_code=201, json={"listener": listener})


LISTENER_ARGS = {"load_balancer_id": LB, "protocol": "HTTP", "protocol_port": 80, "wait": True}


async def test_wait_follows_the_load_balancer_back_to_active(fake_cloud: FakeCloud) -> None:
    application = app(fake_cloud, "high")
    mock_listener_create(fake_cloud, [status("PENDING_UPDATE"), status("ACTIVE")])
    out = await run(application, "load-balancer.listener.create", LISTENER_ARGS)
    assert not out.is_error, out.payload
    data = out.payload["data"]
    assert (data["final"], data["state"], data["resource_id"]) == (True, "ACTIVE", LISTENER)
    assert data["detail"] == {"load_balancer_id": LB}
    assert out.payload["status"] != "accepted"


async def test_load_balancer_in_error_is_a_conflict(fake_cloud: FakeCloud) -> None:
    application = app(fake_cloud, "high")
    mock_listener_create(fake_cloud, [status("PENDING_UPDATE"), status("ERROR")])
    out = await run(application, "load-balancer.listener.create", LISTENER_ARGS)
    assert out.payload["error"]["category"] == "conflict", out.payload
    assert out.payload["error"]["details"]["load_balancer_id"] == LB


async def test_without_wait_the_change_is_only_accepted(fake_cloud: FakeCloud) -> None:
    application = app(fake_cloud, "high")
    mock_listener_create(fake_cloud, [])
    out = await run(application, "load-balancer.listener.create", {**LISTENER_ARGS, "wait": False})
    assert out.payload["status"] == "accepted", out.payload
    assert out.payload["data"]["final"] is False
    assert out.payload["data"]["state"] == "PENDING_CREATE"


async def test_delete_waits_until_the_load_balancer_is_gone(fake_cloud: FakeCloud) -> None:
    application = app(fake_cloud, "high")
    gone = {"status_code": 404, "json": {"faultstring": "not found"}}
    fake_cloud.mocker.get(LB_URL, [status("ACTIVE")] * 4 + [status("PENDING_DELETE"), gone])
    fake_cloud.mocker.get(f"{NEUTRON}/floatingips", json={"floatingips": []})
    fake_cloud.mocker.delete(LB_URL, status_code=204)
    out = await run(
        application, "load-balancer.load_balancer.delete", {"load_balancer_id": LB, "wait": True}
    )
    assert not out.is_error, out.payload
    assert out.payload["data"]["final"] is True
    assert len(history(fake_cloud, "DELETE")) == 1


async def test_preview_says_unknown_when_neutron_is_unreadable(fake_cloud: FakeCloud) -> None:
    application = app(fake_cloud, "high")
    fake_cloud.mocker.get(LB_URL, json={"loadbalancer": lb()})
    fake_cloud.mocker.get(f"{NEUTRON}/floatingips", status_code=403, json={"NeutronError": {}})
    args = {"operation": "load-balancer.load_balancer.delete", "params": {"load_balancer_id": LB}}
    out = await call(application, "execute_service_operation", args)
    deps = out.payload["preview"]["dependencies"]
    assert "unknown floating IP(s) point at the VIP and stop working" in deps


async def test_foreign_member_in_own_pool_is_refused(fake_cloud: FakeCloud) -> None:
    application = app(fake_cloud, "high")
    fake_cloud.mocker.get(f"{OCTAVIA}/lbaas/pools/{POOL}", json=pool())
    fake_cloud.mocker.get(f"{OCTAVIA}/lbaas/pools/{POOL}/members/{MEMBER}", json=member(PROJECT_B))
    out = await run(
        application, "load-balancer.member.delete", {"pool_id": POOL, "member_id": MEMBER}
    )
    assert out.payload["error"]["category"] == "scope_denied", out.payload
    assert not history(fake_cloud, "DELETE")


async def test_member_of_a_foreign_pool_is_refused(fake_cloud: FakeCloud) -> None:
    application = app(fake_cloud, "high")
    fake_cloud.mocker.get(f"{OCTAVIA}/lbaas/pools/{POOL}", json=pool(PROJECT_B))
    fake_cloud.mocker.get(f"{OCTAVIA}/lbaas/pools/{POOL}/members/{MEMBER}", json=member())
    out = await run(
        application, "load-balancer.member.delete", {"pool_id": POOL, "member_id": MEMBER}
    )
    assert out.payload["error"]["category"] == "scope_denied", out.payload
    assert not history(fake_cloud, "DELETE")


async def test_member_delete_waits_for_its_load_balancer(fake_cloud: FakeCloud) -> None:
    application = app(fake_cloud, "high")
    fake_cloud.mocker.get(f"{OCTAVIA}/lbaas/pools/{POOL}", json=pool())
    member_url = f"{OCTAVIA}/lbaas/pools/{POOL}/members/{MEMBER}"
    fake_cloud.mocker.get(member_url, json=member())
    fake_cloud.mocker.delete(member_url, status_code=204)
    fake_cloud.mocker.get(LB_URL, [status("PENDING_UPDATE"), status("ACTIVE")])
    params = {"pool_id": POOL, "member_id": MEMBER, "wait": True}
    out = await run(application, "load-balancer.member.delete", params)
    assert not out.is_error, out.payload
    assert out.payload["data"]["final"] is True
    assert out.payload["data"]["resource_id"] == MEMBER
    assert out.payload["data"]["detail"] == {"load_balancer_id": LB}


async def test_pool_on_a_foreign_listener_is_refused(fake_cloud: FakeCloud) -> None:
    application = app(fake_cloud, "high")
    listener = {"id": LISTENER, "name": "http", "project_id": PROJECT_B, "load_balancers": []}
    fake_cloud.mocker.get(f"{OCTAVIA}/lbaas/listeners/{LISTENER}", json={"listener": listener})
    params = {"protocol": "HTTP", "lb_algorithm": "ROUND_ROBIN", "listener_id": LISTENER}
    out = await run(application, "load-balancer.pool.create", params)
    assert out.payload["error"]["category"] == "scope_denied", out.payload
    assert not history(fake_cloud, "POST", "lbaas/pools")


async def test_monitor_delete_waits_for_the_pools_load_balancer(fake_cloud: FakeCloud) -> None:
    application = app(fake_cloud, "high")
    monitor = {
        "id": MONITOR,
        "name": "hc",
        "project_id": lb()["project_id"],
        "pools": [{"id": POOL}],
    }
    monitor_url = f"{OCTAVIA}/lbaas/healthmonitors/{MONITOR}"
    fake_cloud.mocker.get(monitor_url, json={"healthmonitor": monitor})
    fake_cloud.mocker.delete(monitor_url, status_code=204)
    fake_cloud.mocker.get(f"{OCTAVIA}/lbaas/pools/{POOL}", json=pool())
    fake_cloud.mocker.get(LB_URL, [status("PENDING_UPDATE"), status("ACTIVE")])
    params = {"health_monitor_id": MONITOR, "wait": True}
    out = await run(application, "load-balancer.health_monitor.delete", params)
    assert not out.is_error, out.payload
    assert out.payload["data"]["final"] is True
    assert out.payload["data"]["detail"] == {"load_balancer_id": LB}


async def test_member_get_reads_through_its_pool(fake_cloud: FakeCloud) -> None:
    application = app(fake_cloud)
    fake_cloud.mocker.get(f"{OCTAVIA}/lbaas/pools/{POOL}", json=pool())
    fake_cloud.mocker.get(f"{OCTAVIA}/lbaas/pools/{POOL}/members/{MEMBER}", json=member())
    args = {"resource": "load-balancer.member", "id": MEMBER, "parent_id": POOL}
    out = await call(application, "get_resource", args)
    assert not out.is_error, out.payload
    assert out.payload["data"]["item"]["address"] == "192.0.2.10"


async def test_member_get_in_foreign_pool_is_refused(fake_cloud: FakeCloud) -> None:
    application = app(fake_cloud)
    fake_cloud.mocker.get(f"{OCTAVIA}/lbaas/pools/{POOL}", json=pool(PROJECT_B))
    args = {"resource": "load-balancer.member", "id": MEMBER, "parent_id": POOL}
    out = await call(application, "get_resource", args)
    assert out.payload["error"]["category"] == "scope_denied", out.payload
    assert not history(fake_cloud, "GET", "/members")


# ------------------------------------------------------------------------------- sources

SUBNET = "e1000000-0000-0000-0000-0000000000e3"
NET_OWN = "e0000000-0000-0000-0000-0000000000e4"
NET_OTHER = "e0000000-0000-0000-0000-0000000000e5"


def mock_net(cloud: FakeCloud, net_id: str, project: str, *, shared: bool = False) -> None:
    body = {"id": net_id, "project_id": project, "shared": shared, "router:external": False}
    cloud.mocker.get(f"{NEUTRON}/networks/{net_id}", json={"network": body})


def mock_subnet(cloud: FakeCloud, net_id: str) -> None:
    body = {"id": SUBNET, "network_id": net_id, "cidr": "10.0.0.0/24", "ip_version": 4}
    cloud.mocker.get(f"{NEUTRON}/subnets/{SUBNET}", json={"subnet": body})


MEMBER_ARGS = {"pool_id": POOL, "address": "10.0.0.5", "protocol_port": 80, "subnet_id": SUBNET}


async def test_member_on_a_foreign_private_subnet_is_refused(fake_cloud: FakeCloud) -> None:
    application = app(fake_cloud, "high")
    fake_cloud.mocker.get(f"{OCTAVIA}/lbaas/pools/{POOL}", json=pool())
    mock_subnet(fake_cloud, NET_OTHER)
    mock_net(fake_cloud, NET_OTHER, PROJECT_B)
    out = await run(application, "load-balancer.member.create", MEMBER_ARGS)
    assert out.payload["error"]["category"] == "scope_denied", out.payload
    assert not history(fake_cloud, "POST", "/members")


@pytest.mark.parametrize(("net_id", "project", "shared"), [
    (NET_OWN, None, False), (NET_OTHER, PROJECT_B, True),
])  # fmt: skip
async def test_member_on_a_usable_subnet_is_added(
    fake_cloud: FakeCloud, net_id: str, project: str | None, shared: bool
) -> None:
    application = app(fake_cloud, "high")
    fake_cloud.mocker.get(f"{OCTAVIA}/lbaas/pools/{POOL}", json=pool())
    mock_subnet(fake_cloud, net_id)
    mock_net(fake_cloud, net_id, project or lb()["project_id"], shared=shared)
    fake_cloud.mocker.post(f"{OCTAVIA}/lbaas/pools/{POOL}/members", status_code=201, json=member())
    fake_cloud.mocker.get(LB_URL, json={"loadbalancer": lb()})
    out = await run(application, "load-balancer.member.create", MEMBER_ARGS)
    assert out.payload["status"] == "accepted", out.payload
    (request,) = history(fake_cloud, "POST", "/members")
    assert request.json() == {
        "member": {"address": "10.0.0.5", "protocol_port": 80, "subnet_id": SUBNET}
    }


async def test_listener_with_a_foreign_default_pool_is_refused(fake_cloud: FakeCloud) -> None:
    application = app(fake_cloud, "high")
    fake_cloud.mocker.get(LB_URL, json={"loadbalancer": lb()})
    fake_cloud.mocker.get(f"{OCTAVIA}/lbaas/pools/{POOL}", json=pool(PROJECT_B))
    params = {**LISTENER_ARGS, "default_pool_id": POOL}
    out = await run(application, "load-balancer.listener.create", params)
    assert out.payload["error"]["category"] == "scope_denied", out.payload
    assert not history(fake_cloud, "POST", "/listeners")


async def test_pool_with_a_foreign_load_balancer_is_refused(fake_cloud: FakeCloud) -> None:
    application = app(fake_cloud, "high")
    own = lb()["project_id"]
    listener = {"id": LISTENER, "name": "http", "project_id": own, "load_balancers": [{"id": LB}]}
    fake_cloud.mocker.get(f"{OCTAVIA}/lbaas/listeners/{LISTENER}", json={"listener": listener})
    fake_cloud.mocker.get(LB_URL, json={"loadbalancer": lb(PROJECT_B)})
    params = {
        "protocol": "HTTP",
        "lb_algorithm": "ROUND_ROBIN",
        "listener_id": LISTENER,
        "loadbalancer_id": LB,
    }
    out = await run(application, "load-balancer.pool.create", params)
    assert out.payload["error"]["category"] == "scope_denied", out.payload
    assert not history(fake_cloud, "POST", "lbaas/pools")


async def test_vip_subnet_must_be_on_the_vip_network(fake_cloud: FakeCloud) -> None:
    application = app(fake_cloud, "medium")
    mock_subnet(fake_cloud, NET_OTHER)
    params = {"vip_subnet_id": SUBNET, "vip_network_id": NET_OWN}
    out = await run(application, "load-balancer.load_balancer.create", params)
    assert out.payload["error"]["category"] == "invalid_argument", out.payload
    assert not history(fake_cloud, "POST", "lbaas/loadbalancers")


async def test_vip_subnet_of_a_foreign_private_network_is_refused(fake_cloud: FakeCloud) -> None:
    application = app(fake_cloud, "medium")
    mock_subnet(fake_cloud, NET_OTHER)
    mock_net(fake_cloud, NET_OTHER, PROJECT_B)
    out = await run(application, "load-balancer.load_balancer.create", {"vip_subnet_id": SUBNET})
    assert out.payload["error"]["category"] == "scope_denied", out.payload
    assert not history(fake_cloud, "POST", "lbaas/loadbalancers")


# ------------------------------------------------------------------------------- other changes


async def test_listener_delete_preview_names_the_default_pool(fake_cloud: FakeCloud) -> None:
    application = app(fake_cloud, "high")
    listener = {
        "id": LISTENER,
        "name": "http",
        "protocol": "HTTP",
        "protocol_port": 80,
        "default_pool_id": POOL,
        "project_id": lb()["project_id"],
        "loadbalancers": [{"id": LB}],
    }
    url = f"{OCTAVIA}/lbaas/listeners/{LISTENER}"
    fake_cloud.mocker.get(url, json={"listener": listener})
    fake_cloud.mocker.delete(url, status_code=204)
    fake_cloud.mocker.get(LB_URL, json={"loadbalancer": lb()})
    args = {"operation": "load-balancer.listener.delete", "params": {"listener_id": LISTENER}}
    preview = await call(application, "execute_service_operation", args)
    deps = preview.payload["preview"]["dependencies"]
    assert deps[0] == "HTTP port 80", preview.payload
    assert POOL in deps[1]
    out = await run(application, "load-balancer.listener.delete", {"listener_id": LISTENER})
    assert out.payload["status"] == "accepted", out.payload
    assert len(history(fake_cloud, "DELETE", url)) == 1


async def test_pool_delete_preview_counts_members(fake_cloud: FakeCloud) -> None:
    application = app(fake_cloud, "high")
    url = f"{OCTAVIA}/lbaas/pools/{POOL}"
    fake_cloud.mocker.get(url, json=pool())
    fake_cloud.mocker.get(f"{url}/members", json={"members": [member()["member"]] * 2})
    fake_cloud.mocker.delete(url, status_code=204)
    args = {"operation": "load-balancer.pool.delete", "params": {"pool_id": POOL}}
    preview = await call(application, "execute_service_operation", args)
    assert preview.payload["preview"]["dependencies"] == ["2 member(s) are deleted with it"]
    out = await run(application, "load-balancer.pool.delete", {"pool_id": POOL})
    assert out.payload["status"] == "accepted", out.payload
    assert len(history(fake_cloud, "DELETE", url)) == 1


async def test_monitor_create_sends_its_checks(fake_cloud: FakeCloud) -> None:
    application = app(fake_cloud, "high")
    fake_cloud.mocker.get(f"{OCTAVIA}/lbaas/pools/{POOL}", json=pool())
    fake_cloud.mocker.post(
        f"{OCTAVIA}/lbaas/healthmonitors",
        status_code=201,
        json={"healthmonitor": {"id": MONITOR, "name": "hc"}},
    )
    params = {
        "pool_id": POOL,
        "type": "HTTP",
        "delay": 5,
        "timeout": 3,
        "max_retries": 3,
        "url_path": "/healthz",
        "expected_codes": "200-204",
    }
    out = await run(application, "load-balancer.health_monitor.create", params)
    assert out.payload["status"] == "accepted", out.payload
    (request,) = history(fake_cloud, "POST", "/healthmonitors")
    assert request.json()["healthmonitor"] == {k: v for k, v in params.items()}


@pytest.mark.parametrize("field", [{"url_path": "healthz"}, {"expected_codes": "2xx"}])
async def test_monitor_fields_are_validated(fake_cloud: FakeCloud, field: dict[str, str]) -> None:
    application = app(fake_cloud, "high")
    params = {"pool_id": POOL, "type": "HTTP", "delay": 5, "timeout": 3, "max_retries": 3}
    out = await run(application, "load-balancer.health_monitor.create", {**params, **field})
    assert out.payload["error"]["category"] == "invalid_argument", out.payload
