"""Ironic operations: power waits, maintenance without unfiltered node reads, previews."""

from __future__ import annotations

import json
from typing import Any

import pytest

from openstack_mcp.services import base
from tests.conftest import FakeCloud
from tests.unit.test_extended_tools import IRONIC, NODE, app, node
from tests.unit.test_octavia_ops import run
from tests.unit.test_service_tools import call, history

pytestmark = pytest.mark.anyio

NODE_URL = f"{IRONIC}/nodes/{NODE}"
SECRET = {"driver_info": {"ipmi_password": "hunter2"}, "instance_info": {"configdrive": "cd"}}


@pytest.fixture(autouse=True)
def no_sleep(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(base.time, "sleep", lambda s: None)


def states(cloud: FakeCloud, *bodies: dict[str, Any]) -> None:
    cloud.mocker.get(NODE_URL, [{"json": node(**SECRET, **b)} for b in bodies])


def every_node_read_is_filtered(cloud: FakeCloud) -> None:
    reads = history(cloud, "GET", f"/nodes/{NODE}")
    assert reads
    for request in reads:
        fields = request.qs["fields"][0].split(",")
        assert "driver_info" not in fields
        assert "instance_info" not in fields


POWER_OFF = {"node_id": NODE, "target": "power off", "wait": True}


async def test_power_off_waits_for_the_state(fake_cloud: FakeCloud) -> None:
    application = app(fake_cloud, "high")
    on = {"power_state": "power on"}
    pending = {"power_state": "power on", "target_power_state": "power off"}
    states(fake_cloud, on, on, on, pending, {"power_state": "power off"})
    fake_cloud.mocker.put(f"{NODE_URL}/states/power", status_code=202)
    out = await run(application, "baremetal.node.set_power_state", POWER_OFF)
    assert not out.is_error, out.payload
    data = out.payload["data"]
    assert (data["final"], data["state"]) == (True, "power off")
    assert json.loads(history(fake_cloud, "PUT")[0].text) == {"target": "power off"}
    assert "hunter2" not in out.text
    every_node_read_is_filtered(fake_cloud)


@pytest.mark.parametrize(
    ("target", "start", "end"),
    [("soft power off", "power on", "power off"), ("rebooting", "power off", "power on")],
)
async def test_wait_expects_the_resulting_state(
    fake_cloud: FakeCloud, target: str, start: str, end: str
) -> None:
    application = app(fake_cloud, "high")
    before = {"power_state": start}
    states(fake_cloud, before, before, before, {"power_state": end})
    fake_cloud.mocker.put(f"{NODE_URL}/states/power", status_code=202)
    params = {"node_id": NODE, "target": target, "wait": True}
    out = await run(application, "baremetal.node.set_power_state", params)
    assert not out.is_error, out.payload
    assert (out.payload["data"]["final"], out.payload["data"]["state"]) == (True, end)


async def test_power_error_is_a_conflict(fake_cloud: FakeCloud) -> None:
    application = app(fake_cloud, "high")
    on = {"power_state": "power on"}
    failed = {"power_state": "power on", "last_error": "BMC timeout"}
    states(fake_cloud, on, on, on, failed)
    fake_cloud.mocker.put(f"{NODE_URL}/states/power", status_code=202)
    out = await run(application, "baremetal.node.set_power_state", POWER_OFF)
    error = out.payload["error"]
    assert error["category"] == "conflict", out.payload
    assert "BMC timeout" in error["message"]


async def test_power_without_wait_is_accepted(fake_cloud: FakeCloud) -> None:
    application = app(fake_cloud, "high")
    states(fake_cloud, {})
    fake_cloud.mocker.put(f"{NODE_URL}/states/power", status_code=202)
    params = {"node_id": NODE, "target": "soft rebooting"}
    out = await run(application, "baremetal.node.set_power_state", params)
    assert out.payload["status"] == "accepted", out.payload
    assert (out.payload["data"]["final"], out.payload["data"]["state"]) == (False, "soft rebooting")


async def test_maintenance_never_reads_the_full_node(fake_cloud: FakeCloud) -> None:
    application = app(fake_cloud, "medium")
    states(fake_cloud, {"maintenance": True})
    fake_cloud.mocker.put(f"{NODE_URL}/maintenance", status_code=202)
    fake_cloud.mocker.delete(f"{NODE_URL}/maintenance", status_code=202)
    params = {"node_id": NODE, "reason": "disk swap"}
    out = await run(application, "baremetal.node.set_maintenance", params)
    assert not out.is_error, out.payload
    assert out.payload["data"]["state"] == "maintenance"
    assert json.loads(history(fake_cloud, "PUT", "/maintenance")[0].text) == {"reason": "disk swap"}

    states(fake_cloud, {"maintenance": False})
    out = await run(application, "baremetal.node.unset_maintenance", {"node_id": NODE})
    assert not out.is_error, out.payload
    assert out.payload["data"]["state"] == "active"
    assert len(history(fake_cloud, "DELETE", "/maintenance")) == 1
    assert "hunter2" not in out.text
    every_node_read_is_filtered(fake_cloud)


async def test_maintenance_failure_is_reported(fake_cloud: FakeCloud) -> None:
    application = app(fake_cloud, "medium")
    states(fake_cloud, {})
    fake_cloud.mocker.put(
        f"{NODE_URL}/maintenance", status_code=409, json={"error_message": "node locked"}
    )
    out = await run(application, "baremetal.node.set_maintenance", {"node_id": NODE})
    assert out.payload["error"]["category"] == "conflict", out.payload


async def test_preview_notes_a_protected_node(fake_cloud: FakeCloud) -> None:
    application = app(fake_cloud, "high")
    states(fake_cloud, {"protected": True, "instance_uuid": None})
    params = {"node_id": NODE, "target": "power on"}
    args = {"operation": "baremetal.node.set_power_state", "params": params}
    out = await call(application, "execute_service_operation", args)
    deps = out.payload["preview"]["dependencies"]
    assert deps == [
        "power: power on, provision: active, maintenance: False",
        "the node is protected",
    ]
    assert not history(fake_cloud, "PUT")
