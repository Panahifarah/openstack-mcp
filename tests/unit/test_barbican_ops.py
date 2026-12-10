"""Barbican: references reduced to IDs, consumer previews and the deletions sent."""

from __future__ import annotations

import pytest

from tests.conftest import FakeCloud
from tests.unit.test_extended_tools import BARBICAN, SECRET, app, secret_body
from tests.unit.test_octavia_ops import run
from tests.unit.test_service_tools import call, history

pytestmark = pytest.mark.anyio

CONTAINER = "c0c00000-0000-0000-0000-000000000001"
ORDER = "0d000000-0000-0000-0000-000000000001"
KEY = "5ec00000-0000-0000-0000-000000000002"


async def test_container_lists_secret_ids_not_endpoints(fake_cloud: FakeCloud) -> None:
    application = app(fake_cloud)
    body = {
        "container_ref": f"{BARBICAN}/containers/{CONTAINER}",
        "name": "tls",
        "type": "certificate",
        "status": "ACTIVE",
        "secret_refs": [
            {"name": "certificate", "secret_ref": f"{BARBICAN}/secrets/{SECRET}"},
            {"secret_ref": f"{BARBICAN}/secrets/{KEY}/"},
        ],
    }
    fake_cloud.mocker.get(f"{BARBICAN}/containers/{CONTAINER}", json=body)
    out = await call(
        application, "get_resource", {"resource": "key-manager.container", "id": CONTAINER}
    )
    assert not out.is_error, out.payload
    assert out.payload["data"]["item"]["secret_ids"] == {"certificate": SECRET, "1": KEY}
    assert "barbican.example.com" not in out.text


async def test_order_names_its_secret_by_id(fake_cloud: FakeCloud) -> None:
    application = app(fake_cloud)
    body = {
        "order_ref": f"{BARBICAN}/orders/{ORDER}",
        "type": "key",
        "status": "ACTIVE",
        "secret_ref": f"{BARBICAN}/secrets/{SECRET}",
    }
    fake_cloud.mocker.get(f"{BARBICAN}/orders/{ORDER}", json=body)
    out = await call(application, "get_resource", {"resource": "key-manager.order", "id": ORDER})
    assert out.payload["data"]["item"]["secret_id"] == SECRET, out.payload
    assert "barbican.example.com" not in out.text


async def test_secret_without_consumers_is_deleted(fake_cloud: FakeCloud) -> None:
    application = app(fake_cloud, "high")
    fake_cloud.mocker.get(f"{BARBICAN}/secrets/{SECRET}", json=secret_body())
    fake_cloud.mocker.get(
        f"{BARBICAN}/secrets/{SECRET}/consumers", json={"consumers": [], "total": 0}
    )
    fake_cloud.mocker.delete(f"{BARBICAN}/secrets/{SECRET}", status_code=204)
    args = {"operation": "key-manager.secret.delete", "params": {"secret_id": SECRET}}
    preview = await call(application, "execute_service_operation", args)
    assert preview.payload["preview"]["dependencies"] == ["0 registered consumer(s)"]
    assert preview.payload["preview"]["targets"][0]["name"] == "db-key"
    out = await run(application, "key-manager.secret.delete", {"secret_id": SECRET})
    assert out.payload["status"] == "completed", out.payload
    assert len(history(fake_cloud, "DELETE", f"/secrets/{SECRET}")) == 1
    assert not history(fake_cloud, "GET", "/payload")


async def test_container_delete_names_it_and_deletes(fake_cloud: FakeCloud) -> None:
    application = app(fake_cloud, "high")
    url = f"{BARBICAN}/containers/{CONTAINER}"
    fake_cloud.mocker.get(url, json={"container_ref": url, "name": "tls", "secret_refs": []})
    fake_cloud.mocker.delete(url, status_code=204)
    args = {"operation": "key-manager.container.delete", "params": {"container_id": CONTAINER}}
    preview = await call(application, "execute_service_operation", args)
    assert preview.payload["preview"]["targets"][0]["name"] == "tls", preview.payload
    out = await run(application, "key-manager.container.delete", {"container_id": CONTAINER})
    assert out.payload["status"] == "completed", out.payload
    assert len(history(fake_cloud, "DELETE", url)) == 1
