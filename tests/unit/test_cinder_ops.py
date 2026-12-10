"""Cinder operations: sources and restore targets of other projects, waiting, previews."""

from __future__ import annotations

from typing import Any

import pytest

from openstack_mcp.services import base
from tests.conftest import PROJECT_A, PROJECT_B, FakeCloud
from tests.unit.test_service_tools import BACKUP, CINDER, VOL, VOL_B, app_for, call, history, volume

pytestmark = pytest.mark.anyio

SNAP = "5a000000-0000-0000-0000-000000000001"
NEW = "70000000-0000-0000-0000-0000000000ff"


@pytest.fixture(autouse=True)
def no_sleep(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(base.time, "sleep", lambda s: None)


async def run(application: Any, tool: str, args: dict[str, Any]) -> Any:
    """Call a tool; confirm with the token when it answers with a preview."""
    out = await call(application, tool, args)
    if out.payload.get("status") != "preview":
        return out
    token = out.payload["confirmation"]["token"]
    return await call(application, tool, {**args, "confirmation_token": token})


def vol(vid: str, status: str, project: str = PROJECT_A) -> dict[str, Any]:
    return {"json": {"volume": volume(vid, status=status, attachments=[], **{
        "os-vol-tenant-attr:tenant_id": project})}}  # fmt: skip


def mock_create(cloud: FakeCloud, statuses: list[str]) -> None:
    created = volume(NEW, status="creating", attachments=[])
    cloud.mocker.post(f"{CINDER}/volumes", status_code=202, json={"volume": created})
    cloud.mocker.get(f"{CINDER}/volumes/{NEW}", [vol(NEW, s) for s in statuses])


async def test_volume_from_a_foreign_snapshot_is_refused(fake_cloud: FakeCloud) -> None:
    application = app_for(fake_cloud, "medium")
    snapshot = {"id": SNAP, "status": "available", "volume_id": VOL_B,
                "os-extended-snapshot-attributes:project_id": PROJECT_B}  # fmt: skip
    fake_cloud.mocker.get(f"{CINDER}/snapshots/{SNAP}", json={"snapshot": snapshot})
    out = await run(application, "create_volume", {"size": 10, "snapshot_id": SNAP})
    assert out.payload["error"]["category"] == "scope_denied", out.payload
    assert not history(fake_cloud, "POST", "/volumes")


async def test_volume_from_a_foreign_volume_is_refused(fake_cloud: FakeCloud) -> None:
    application = app_for(fake_cloud, "medium")
    fake_cloud.mocker.get(f"{CINDER}/volumes/{VOL_B}", **vol(VOL_B, "available", PROJECT_B))
    out = await run(application, "create_volume", {"size": 10, "source_volume_id": VOL_B})
    assert out.payload["error"]["category"] == "scope_denied", out.payload
    assert not history(fake_cloud, "POST", "/volumes")


async def test_create_waits_until_available(fake_cloud: FakeCloud) -> None:
    application = app_for(fake_cloud, "medium")
    mock_create(fake_cloud, ["creating", "creating", "available"])
    out = await run(application, "create_volume", {"size": 1, "wait": True})
    assert not out.is_error, out.payload
    assert (out.payload["data"]["final"], out.payload["data"]["state"]) == (True, "available")


async def test_create_that_fails_is_a_conflict(fake_cloud: FakeCloud) -> None:
    application = app_for(fake_cloud, "medium")
    mock_create(fake_cloud, ["creating", "creating", "error"])
    out = await run(application, "create_volume", {"size": 1, "wait": True})
    assert out.payload["error"]["category"] == "conflict", out.payload
    assert out.payload["error"]["details"]["volume_id"] == NEW


async def test_create_without_wait_is_accepted(fake_cloud: FakeCloud) -> None:
    application = app_for(fake_cloud, "medium")
    mock_create(fake_cloud, ["creating"])
    out = await run(application, "create_volume", {"size": 1})
    assert out.payload["status"] == "accepted", out.payload
    assert out.payload["data"]["final"] is False


async def test_extend_waits_for_in_use(fake_cloud: FakeCloud) -> None:
    application = app_for(fake_cloud, "medium")
    fake_cloud.mocker.get(
        f"{CINDER}/volumes/{VOL}",
        [vol(VOL, "in-use"), vol(VOL, "in-use"), vol(VOL, "extending"), vol(VOL, "in-use")],
    )
    fake_cloud.mocker.post(f"{CINDER}/volumes/{VOL}/action", status_code=202)
    out = await run(application, "extend_volume", {"volume_id": VOL, "new_size": 20, "wait": True})
    assert not out.is_error, out.payload
    assert out.payload["data"]["final"] is True
    sent = history(fake_cloud, "POST", "/action")
    assert [r.json() for r in sent] == [{"os-extend": {"new_size": 20}}]


async def test_restore_over_a_foreign_volume_is_refused(fake_cloud: FakeCloud) -> None:
    application = app_for(fake_cloud, "high")
    fake_cloud.mocker.get(
        f"{CINDER}/backups/{BACKUP}",
        json={"backup": {"id": BACKUP, "status": "available", "project_id": PROJECT_A}},
    )
    fake_cloud.mocker.get(f"{CINDER}/volumes/{VOL_B}", **vol(VOL_B, "available", PROJECT_B))
    params = {"backup_id": BACKUP, "volume_id": VOL_B}
    args = {"operation": "block-storage.backup.restore", "params": params}
    out = await call(application, "execute_service_operation", args)
    # refused by the preview itself: it never describes another project's volume
    assert out.payload["error"]["category"] == "scope_denied", out.payload
    assert "data" not in out.text
    assert not history(fake_cloud, "POST", "/restore")


async def test_restore_target_is_checked_again_at_execution(fake_cloud: FakeCloud) -> None:
    application = app_for(fake_cloud, "high")
    fake_cloud.mocker.get(
        f"{CINDER}/backups/{BACKUP}",
        json={"backup": {"id": BACKUP, "status": "available", "project_id": PROJECT_A}},
    )
    fake_cloud.mocker.get(f"{CINDER}/volumes/{VOL_B}", **vol(VOL_B, "available"))
    params = {"backup_id": BACKUP, "volume_id": VOL_B}
    args = {"operation": "block-storage.backup.restore", "params": params}
    preview = await call(application, "execute_service_operation", args)
    token = preview.payload["confirmation"]["token"]
    fake_cloud.mocker.get(f"{CINDER}/volumes/{VOL_B}", **vol(VOL_B, "available", PROJECT_B))
    out = await call(
        application, "execute_service_operation", {**args, "confirmation_token": token}
    )
    assert out.payload["error"]["category"] == "scope_denied", out.payload
    assert not history(fake_cloud, "POST", "/restore")


async def test_backup_delete_preview_names_dependent_backups(fake_cloud: FakeCloud) -> None:
    application = app_for(fake_cloud, "high")
    backup = {"id": BACKUP, "status": "available", "size": 10, "volume_id": VOL,
              "project_id": PROJECT_A, "has_dependent_backups": True}  # fmt: skip
    fake_cloud.mocker.get(f"{CINDER}/backups/{BACKUP}", json={"backup": backup})
    args = {"operation": "block-storage.backup.delete", "params": {"backup_id": BACKUP}}
    out = await call(application, "execute_service_operation", args)
    deps = out.payload["preview"]["dependencies"]
    assert deps[0] == f"status available, 10 GiB, volume {VOL}"
    assert "Cinder refuses the deletion" in deps[1]


async def test_delete_waits_until_the_volume_is_gone(fake_cloud: FakeCloud) -> None:
    application = app_for(fake_cloud, "high")
    gone = {"status_code": 404, "json": {"itemNotFound": {"message": "not found"}}}
    fake_cloud.mocker.get(
        f"{CINDER}/volumes/{VOL}",
        [vol(VOL, "available")] * 4 + [vol(VOL, "deleting"), gone],
    )
    fake_cloud.mocker.get(f"{CINDER}/snapshots/detail", json={"snapshots": []})
    fake_cloud.mocker.delete(f"{CINDER}/volumes/{VOL}", status_code=202)
    out = await run(application, "delete_volume", {"volume_id": VOL, "wait": True})
    assert not out.is_error, out.payload
    assert out.payload["data"]["final"] is True
    assert len(history(fake_cloud, "DELETE")) == 1


async def test_retype_is_accepted_with_the_new_type(fake_cloud: FakeCloud) -> None:
    application = app_for(fake_cloud, "high")
    fake_cloud.mocker.get(f"{CINDER}/volumes/{VOL}", **vol(VOL, "available"))
    fake_cloud.mocker.get(f"{CINDER}/snapshots/detail", json={"snapshots": []})
    fake_cloud.mocker.post(f"{CINDER}/volumes/{VOL}/action", status_code=202)
    params = {"volume_id": VOL, "new_type": "ssd", "migration_policy": "on-demand"}
    args = {"operation": "block-storage.volume.retype", "params": params}
    out = await run(application, "execute_service_operation", args)
    assert out.payload["status"] == "accepted", out.payload
    assert out.payload["data"]["detail"] == {"new_type": "ssd"}
    sent = history(fake_cloud, "POST", "/action")[-1].json()
    assert sent == {"os-retype": {"new_type": "ssd", "migration_policy": "on-demand"}}


# ------------------------------------------------------------------------------- more operations


def op(name: str, params: dict[str, Any]) -> dict[str, Any]:
    return {"operation": f"block-storage.{name}", "params": params}


async def test_update_sends_only_the_given_fields(fake_cloud: FakeCloud) -> None:
    application = app_for(fake_cloud, "low")
    fake_cloud.mocker.get(f"{CINDER}/volumes/{VOL}", **vol(VOL, "available"))
    fake_cloud.mocker.put(f"{CINDER}/volumes/{VOL}", json={"volume": volume(VOL, name="db")})
    out = await run(
        application,
        "execute_service_operation",
        op("volume.update", {"volume_id": VOL, "name": "db"}),
    )
    assert out.payload["status"] == "completed", out.payload
    (request,) = history(fake_cloud, "PUT", f"/volumes/{VOL}")
    assert request.json() == {"volume": {"name": "db"}}


async def test_update_without_fields_is_refused(fake_cloud: FakeCloud) -> None:
    application = app_for(fake_cloud, "low")
    fake_cloud.mocker.get(f"{CINDER}/volumes/{VOL}", **vol(VOL, "available"))
    out = await run(
        application, "execute_service_operation", op("volume.update", {"volume_id": VOL})
    )
    assert out.payload["error"]["category"] == "invalid_argument", out.payload
    assert not history(fake_cloud, "PUT")


async def test_extend_must_grow(fake_cloud: FakeCloud) -> None:
    application = app_for(fake_cloud, "medium")
    fake_cloud.mocker.get(f"{CINDER}/volumes/{VOL}", **vol(VOL, "available"))
    params = {"volume_id": VOL, "new_size": 10}
    out = await run(application, "execute_service_operation", op("volume.extend", params))
    assert out.payload["error"]["category"] == "invalid_argument", out.payload
    assert "must exceed 10 GiB" in out.payload["error"]["message"]
    assert not history(fake_cloud, "POST", "/action")


async def test_delete_preview_lists_attachments_snapshots_and_boot(fake_cloud: FakeCloud) -> None:
    application = app_for(fake_cloud, "high")
    body = volume(VOL, bootable="true")
    fake_cloud.mocker.get(f"{CINDER}/volumes/{VOL}", json={"volume": body})
    fake_cloud.mocker.get(
        f"{CINDER}/snapshots/detail", json={"snapshots": [{"id": SNAP, "volume_id": VOL}]}
    )
    out = await call(
        application, "execute_service_operation", op("volume.delete", {"volume_id": VOL})
    )
    assert out.payload["preview"]["dependencies"] == [
        "status in-use, 10 GiB",
        "attached to server srv1 as /dev/vdb",
        "1 snapshot(s) depend on it",
        "the volume is bootable",
    ], out.payload
    (listing,) = history(fake_cloud, "GET", "/snapshots/detail")
    assert listing.qs["volume_id"] == [VOL]


async def test_snapshot_create_and_delete(fake_cloud: FakeCloud) -> None:
    application = app_for(fake_cloud, "high")
    fake_cloud.mocker.get(f"{CINDER}/volumes/{VOL}", **vol(VOL, "available"))
    snapshot = {"id": SNAP, "name": "s", "status": "creating", "volume_id": VOL,
                "os-extended-snapshot-attributes:project_id": PROJECT_A}  # fmt: skip
    fake_cloud.mocker.post(f"{CINDER}/snapshots", status_code=202, json={"snapshot": snapshot})
    params = {"volume_id": VOL, "name": "s"}
    out = await run(application, "execute_service_operation", op("snapshot.create", params))
    assert out.payload["status"] == "accepted", out.payload
    assert history(fake_cloud, "POST", "/snapshots")[0].json()["snapshot"]["volume_id"] == VOL
    fake_cloud.mocker.get(f"{CINDER}/snapshots/{SNAP}", json={"snapshot": snapshot})
    fake_cloud.mocker.delete(f"{CINDER}/snapshots/{SNAP}", status_code=202)
    out = await run(
        application, "execute_service_operation", op("snapshot.delete", {"snapshot_id": SNAP})
    )
    assert out.payload["data"]["state"] == "deleting", out.payload
    assert len(history(fake_cloud, "DELETE", f"/snapshots/{SNAP}")) == 1


async def test_foreign_snapshot_delete_is_refused(fake_cloud: FakeCloud) -> None:
    application = app_for(fake_cloud, "high")
    snapshot = {"id": SNAP, "os-extended-snapshot-attributes:project_id": PROJECT_B}
    fake_cloud.mocker.get(f"{CINDER}/snapshots/{SNAP}", json={"snapshot": snapshot})
    out = await run(
        application, "execute_service_operation", op("snapshot.delete", {"snapshot_id": SNAP})
    )
    assert out.payload["error"]["category"] == "scope_denied", out.payload
    assert not history(fake_cloud, "DELETE")


async def test_backup_create_restore_and_delete(fake_cloud: FakeCloud) -> None:
    application = app_for(fake_cloud, "high")
    fake_cloud.mocker.get(f"{CINDER}/volumes/{VOL}", **vol(VOL, "in-use"))
    backup = {"id": BACKUP, "name": "b", "status": "creating", "volume_id": VOL, "size": 10,
              "project_id": PROJECT_A, "has_dependent_backups": False}  # fmt: skip
    fake_cloud.mocker.post(f"{CINDER}/backups", status_code=202, json={"backup": backup})
    params = {"volume_id": VOL, "name": "b", "is_incremental": True, "force": True}
    out = await run(application, "execute_service_operation", op("backup.create", params))
    assert out.payload["status"] == "accepted", out.payload
    sent = history(fake_cloud, "POST", f"{CINDER}/backups")[0].json()["backup"]
    assert (sent["volume_id"], sent["incremental"], sent["force"]) == (VOL, True, True)

    fake_cloud.mocker.get(f"{CINDER}/backups/{BACKUP}", json={"backup": backup})
    fake_cloud.mocker.post(
        f"{CINDER}/backups/{BACKUP}/restore",
        status_code=202,
        json={"restore": {"backup_id": BACKUP, "volume_id": NEW}},
    )
    args = op("backup.restore", {"backup_id": BACKUP, "name": "copy"})
    preview = await call(application, "execute_service_operation", args)
    assert preview.payload["preview"]["dependencies"] == ["restores into a new volume"]
    out = await run(application, "execute_service_operation", args)
    assert out.payload["data"]["resource_id"] == NEW, out.payload
    assert history(fake_cloud, "POST", "/restore")[0].json() == {"restore": {"name": "copy"}}

    fake_cloud.mocker.delete(f"{CINDER}/backups/{BACKUP}", status_code=202)
    out = await run(
        application, "execute_service_operation", op("backup.delete", {"backup_id": BACKUP})
    )
    assert out.payload["data"]["state"] == "deleting", out.payload
    assert len(history(fake_cloud, "DELETE", f"/backups/{BACKUP}")) == 1
