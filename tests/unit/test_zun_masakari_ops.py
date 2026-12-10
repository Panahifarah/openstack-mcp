"""Zun container deletion and Masakari host maintenance: requests sent and results."""

from __future__ import annotations

import json

import pytest

from tests.conftest import FakeCloud
from tests.unit import test_declared_services as declared
from tests.unit.test_declared_services import CONTAINER, ZUN, container, sent
from tests.unit.test_extended_tools import MASAKARI
from tests.unit.test_extended_tools import app as extended_app
from tests.unit.test_octavia_ops import run
from tests.unit.test_service_tools import call

pytestmark = pytest.mark.anyio

SEGMENT = "5e600000-0000-0000-0000-000000000001"
HOST = "40500000-0000-0000-0000-000000000001"
HOST_URL = f"{MASAKARI}/segments/{SEGMENT}/hosts/{HOST}"


async def test_container_delete_preview_shows_status_then_deletes(fake_cloud: FakeCloud) -> None:
    application = declared.app(fake_cloud, "high")
    fake_cloud.mocker.get(f"{ZUN}/containers/{CONTAINER}", json=container())
    fake_cloud.mocker.delete(f"{ZUN}/containers/{CONTAINER}", status_code=204)
    args = {
        "operation": "application-container.container.delete",
        "params": {"container_id": CONTAINER},
    }
    preview = await call(application, "execute_service_operation", args)
    assert preview.payload["preview"]["dependencies"] == ["status: Running"], preview.payload
    out = await declared.confirm(application, args)
    assert out.payload["status"] == "accepted", out.payload
    assert out.payload["data"]["state"] == "Deleting"
    assert len(sent(fake_cloud, "DELETE", f"/container/v1/containers/{CONTAINER}")) == 1


def host(on_maintenance: bool) -> dict[str, object]:
    body = {"uuid": HOST, "name": "cmp-1", "on_maintenance": on_maintenance}
    return {"host": {**body, "failover_segment_id": SEGMENT}}


@pytest.mark.parametrize(("action", "value", "state"), [
    ("set_maintenance", True, "maintenance"), ("unset_maintenance", False, "active"),
])  # fmt: skip
async def test_host_maintenance_sends_the_flag(
    fake_cloud: FakeCloud, action: str, value: bool, state: str
) -> None:
    application = extended_app(fake_cloud, "medium")
    fake_cloud.mocker.get(HOST_URL, json=host(not value))
    fake_cloud.mocker.put(HOST_URL, json=host(value))
    params = {"segment_id": SEGMENT, "host_id": HOST}
    out = await run(application, f"instance-ha.host.{action}", params)
    assert out.payload["status"] == "completed", out.payload
    assert out.payload["data"]["state"] == state
    assert out.payload["data"]["resource_name"] == "cmp-1"
    (request,) = [r for r in fake_cloud.mocker.request_history if r.method == "PUT"]
    assert json.loads(request.body) == {"host": {"on_maintenance": value}}
