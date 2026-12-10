"""Swift: container listings, creation and deletion, and object sizes from headers."""

from __future__ import annotations

import pytest

from tests.conftest import FakeCloud
from tests.unit.test_extended_tools import SWIFT, app
from tests.unit.test_octavia_ops import run
from tests.unit.test_service_tools import call, history

pytestmark = pytest.mark.anyio


async def test_container_listing_reports_counts(fake_cloud: FakeCloud) -> None:
    application = app(fake_cloud)
    rows = [{"name": "backups", "count": 3, "bytes": 4096}]
    fake_cloud.mocker.get(
        f"{SWIFT}/", json=lambda request, context: [] if "marker" in request.qs else rows
    )
    out = await call(application, "list_containers", {})
    assert not out.is_error, out.payload
    (item,) = out.payload["data"]["items"]
    assert (item["name"], item["object_count"], item["bytes_used"]) == ("backups", 3, 4096)


async def test_container_create_sends_put(fake_cloud: FakeCloud) -> None:
    application = app(fake_cloud, "low")
    fake_cloud.mocker.put(f"{SWIFT}/backups", status_code=201)
    out = await run(application, "object-store.container.create", {"container": "backups"})
    assert out.payload["status"] == "completed", out.payload
    assert out.payload["data"]["resource_id"] == "backups"
    assert len(history(fake_cloud, "PUT", f"{SWIFT}/backups")) == 1


async def test_empty_container_is_deleted(fake_cloud: FakeCloud) -> None:
    application = app(fake_cloud, "high")
    headers = {"X-Container-Object-Count": "0", "X-Container-Bytes-Used": "0"}
    fake_cloud.mocker.head(f"{SWIFT}/backups", headers=headers)
    fake_cloud.mocker.delete(f"{SWIFT}/backups", status_code=204)
    args = {"operation": "object-store.container.delete", "params": {"container": "backups"}}
    preview = await call(application, "execute_service_operation", args)
    assert preview.payload["preview"]["dependencies"] == ["0 object(s), 0 bytes"]
    out = await run(application, "object-store.container.delete", {"container": "backups"})
    assert out.payload["status"] == "completed", out.payload
    assert len(history(fake_cloud, "DELETE", f"{SWIFT}/backups")) == 1


async def test_object_delete_sends_delete(fake_cloud: FakeCloud) -> None:
    application = app(fake_cloud, "high")
    url = f"{SWIFT}/backups/a.gz"
    fake_cloud.mocker.head(url, headers={"Content-Length": "12"})
    fake_cloud.mocker.delete(url, status_code=204)
    out = await run(
        application, "object-store.object.delete", {"container": "backups", "object": "a.gz"}
    )
    assert out.payload["data"]["resource_id"] == "backups/a.gz", out.payload
    assert len(history(fake_cloud, "DELETE", url)) == 1


async def test_object_size_comes_from_its_header(fake_cloud: FakeCloud) -> None:
    application = app(fake_cloud)
    fake_cloud.mocker.head(f"{SWIFT}/backups/a.gz", headers={"Content-Length": "12"})
    args = {"resource": "object-store.object", "id": "a.gz", "parent_id": "backups"}
    out = await call(application, "get_resource", args)
    assert out.payload["data"]["item"]["size"] == 12, out.payload
