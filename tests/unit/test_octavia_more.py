"""Octavia: pool creation and its load balancer, input checks, timeouts, cascade preview."""

from __future__ import annotations

from itertools import count
from types import SimpleNamespace
from typing import Any

import pytest

from openstack_mcp.services import base
from tests.conftest import FakeCloud
from tests.unit.test_extended_tools import LB, LISTENER, OCTAVIA, POOL, app, lb
from tests.unit.test_octavia_ops import (
    LB_URL,
    LISTENER_ARGS,
    MEMBER,
    member,
    mock_listener_create,
    pool,
    run,
    status,
)
from tests.unit.test_service_tools import NEUTRON, call, history

pytestmark = pytest.mark.anyio

POOL_URL = f"{OCTAVIA}/lbaas/pools/{POOL}"
LISTENER_URL = f"{OCTAVIA}/lbaas/listeners/{LISTENER}"
POOL_ARGS = {"protocol": "HTTP", "lb_algorithm": "ROUND_ROBIN"}


@pytest.fixture(autouse=True)
def no_sleep(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(base.time, "sleep", lambda s: None)


@pytest.fixture
def expired(monkeypatch: pytest.MonkeyPatch) -> None:
    """Every poll deadline has passed after the first check (only base's clock is replaced)."""
    ticks = count(step=10_000)
    clock = SimpleNamespace(monotonic=lambda: float(next(ticks)), sleep=lambda s: None)
    monkeypatch.setattr(base, "time", clock)


def own_listener(**extra: Any) -> dict[str, Any]:
    body = {"id": LISTENER, "name": "http", "project_id": lb()["project_id"]}
    return {"listener": {**body, "protocol": "HTTP", "protocol_port": 80, **extra}}


# --------------------------------------------------------------------------- pools


async def test_pool_on_own_load_balancer_waits_for_it(fake_cloud: FakeCloud) -> None:
    application = app(fake_cloud, "medium")
    fake_cloud.mocker.get(LB_URL, [status("ACTIVE"), status("PENDING_UPDATE"), status("ACTIVE")])
    fake_cloud.mocker.post(f"{OCTAVIA}/lbaas/pools", status_code=201, json=pool())
    out = await run(
        application, "load-balancer.pool.create", {**POOL_ARGS, "loadbalancer_id": LB, "wait": True}
    )
    assert not out.is_error, out.payload
    data = out.payload["data"]
    assert (data["final"], data["state"], data["resource_id"]) == (True, "ACTIVE", POOL)
    body = history(fake_cloud, "POST", "lbaas/pools")[0].json()["pool"]
    assert body["loadbalancer_id"] == LB
    assert "wait" not in body


async def test_pool_on_a_listener_finds_the_load_balancer_through_it(fake_cloud: FakeCloud) -> None:
    application = app(fake_cloud, "medium")
    fake_cloud.mocker.get(LISTENER_URL, json=own_listener(loadbalancers=[{"id": LB}]))
    created = {"pool": {**pool()["pool"], "loadbalancers": []}}
    fake_cloud.mocker.post(f"{OCTAVIA}/lbaas/pools", status_code=201, json=created)
    fake_cloud.mocker.get(LB_URL, [status("PENDING_UPDATE"), status("ACTIVE")])
    params = {**POOL_ARGS, "listener_id": LISTENER, "wait": True}
    out = await run(application, "load-balancer.pool.create", params)
    assert not out.is_error, out.payload
    assert out.payload["data"]["final"] is True
    assert out.payload["data"]["detail"] == {"load_balancer_id": LB}
    assert history(fake_cloud, "GET", LB_URL)


async def test_pool_on_a_listener_takes_the_load_balancer_from_the_pool(
    fake_cloud: FakeCloud,
) -> None:
    application = app(fake_cloud, "medium")
    fake_cloud.mocker.get(LISTENER_URL, json=own_listener(loadbalancers=[]))
    fake_cloud.mocker.post(f"{OCTAVIA}/lbaas/pools", status_code=201, json=pool())
    fake_cloud.mocker.get(LB_URL, [status("PENDING_UPDATE"), status("ACTIVE")])
    params = {**POOL_ARGS, "listener_id": LISTENER, "wait": True}
    out = await run(application, "load-balancer.pool.create", params)
    assert not out.is_error, out.payload
    assert out.payload["data"]["final"] is True
    assert out.payload["data"]["detail"] == {"load_balancer_id": LB}


async def test_pool_needs_a_parent(fake_cloud: FakeCloud) -> None:
    application = app(fake_cloud, "medium")
    out = await run(application, "load-balancer.pool.create", POOL_ARGS)
    assert out.payload["error"]["category"] == "invalid_argument", out.payload
    assert not history(fake_cloud, "POST", "lbaas/pools")


async def test_pool_lists_its_load_balancers_and_listeners(fake_cloud: FakeCloud) -> None:
    application = app(fake_cloud)
    body = {"pool": {**pool()["pool"], "listeners": [{"id": LISTENER}]}}
    fake_cloud.mocker.get(POOL_URL, json=body)
    out = await call(application, "get_resource", {"resource": "load-balancer.pool", "id": POOL})
    assert not out.is_error, out.payload
    item = out.payload["data"]["item"]
    assert (item["loadbalancer_ids"], item["listener_ids"]) == ([LB], [LISTENER])


async def test_member_without_subnet_skips_the_network_check(fake_cloud: FakeCloud) -> None:
    application = app(fake_cloud, "medium")
    fake_cloud.mocker.get(POOL_URL, json=pool())
    fake_cloud.mocker.post(f"{POOL_URL}/members", status_code=201, json=member())
    params = {"pool_id": POOL, "address": "192.0.2.10", "protocol_port": 80}
    out = await run(application, "load-balancer.member.create", params)
    assert not out.is_error, out.payload
    assert out.payload["data"]["resource_id"] == MEMBER
    assert not history(fake_cloud, "GET", NEUTRON)


# --------------------------------------------------------------------------- input checks


@pytest.mark.parametrize(
    ("operation", "params"),
    [
        ("load_balancer.create", {"vip_network_id": LB, "vip_address": "not-an-ip"}),
        ("load_balancer.create", {"name": "no-vip"}),
        ("listener.create", {**LISTENER_ARGS, "allowed_cidrs": ["10.0.0.0/33"]}),
    ],
)
async def test_invalid_input_is_refused(
    fake_cloud: FakeCloud, operation: str, params: dict[str, Any]
) -> None:
    application = app(fake_cloud, "high")
    args = {"operation": f"load-balancer.{operation}", "params": params}
    out = await call(application, "execute_service_operation", args)
    error = out.payload["error"]
    assert error["category"] == "invalid_argument", out.payload
    assert [p["field"] for p in error["details"]["problems"]] != ["operation"], error
    assert not history(fake_cloud, "POST", OCTAVIA)


# --------------------------------------------------------------------------- timeouts


@pytest.mark.usefixtures("expired")
async def test_settle_timeout_is_accepted_with_a_warning(fake_cloud: FakeCloud) -> None:
    application = app(fake_cloud, "high")
    mock_listener_create(fake_cloud, [status("PENDING_UPDATE")])
    out = await run(application, "load-balancer.listener.create", LISTENER_ARGS)
    assert out.payload["status"] == "accepted", out.payload
    data = out.payload["data"]
    assert (data["final"], data["state"]) == (False, "PENDING_UPDATE")
    assert "Timed out waiting; the change may still finish." in out.payload["warnings"]


@pytest.mark.usefixtures("expired")
async def test_delete_timeout_is_accepted_with_a_warning(fake_cloud: FakeCloud) -> None:
    application = app(fake_cloud, "high")
    fake_cloud.mocker.get(LB_URL, json={"loadbalancer": lb()})
    fake_cloud.mocker.get(f"{NEUTRON}/floatingips", json={"floatingips": []})
    fake_cloud.mocker.delete(LB_URL, status_code=204)
    params = {"load_balancer_id": LB, "wait": True}
    out = await run(application, "load-balancer.load_balancer.delete", params)
    assert out.payload["status"] == "accepted", out.payload
    assert out.payload["data"]["final"] is False
    assert "Timed out waiting; the deletion may still finish." in out.payload["warnings"]


# --------------------------------------------------------------------------- previews


async def test_cascade_preview_without_a_vip_port(fake_cloud: FakeCloud) -> None:
    application = app(fake_cloud, "high")
    body = lb(vip_port_id=None, pools=[{"id": POOL}])
    fake_cloud.mocker.get(LB_URL, json={"loadbalancer": body})
    params = {"load_balancer_id": LB, "cascade": True}
    args = {"operation": "load-balancer.load_balancer.delete", "params": params}
    out = await call(application, "execute_service_operation", args)
    deps = out.payload["preview"]["dependencies"]
    assert "1 listener(s), 1 pool(s)" in deps, deps
    assert deps[-1].startswith("cascade: every listener, pool, member and monitor")
    assert not any("floating IP" in d for d in deps)
    assert not history(fake_cloud, "GET", NEUTRON)


async def test_plain_delete_preview_has_no_cascade_line(fake_cloud: FakeCloud) -> None:
    application = app(fake_cloud, "high")
    fake_cloud.mocker.get(LB_URL, json={"loadbalancer": lb(vip_port_id=None)})
    args = {"operation": "load-balancer.load_balancer.delete", "params": {"load_balancer_id": LB}}
    out = await call(application, "execute_service_operation", args)
    assert not any(d.startswith("cascade") for d in out.payload["preview"]["dependencies"])


async def test_listener_without_default_pool_preview(fake_cloud: FakeCloud) -> None:
    application = app(fake_cloud, "high")
    fake_cloud.mocker.get(LISTENER_URL, json=own_listener(loadbalancers=[{"id": LB}]))
    fake_cloud.mocker.get(LB_URL, json={"loadbalancer": lb()})
    args = {"operation": "load-balancer.listener.delete", "params": {"listener_id": LISTENER}}
    out = await call(application, "execute_service_operation", args)
    assert out.payload["preview"]["dependencies"] == ["HTTP port 80"], out.payload
