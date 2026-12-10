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
