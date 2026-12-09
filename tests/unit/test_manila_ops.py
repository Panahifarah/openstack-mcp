"""Manila operations: snapshot owners, share sources, waiting, access rules."""

from __future__ import annotations

import json
from typing import Any

import pytest

from openstack_mcp.services import base
from tests.conftest import PROJECT_A, PROJECT_B, FakeCloud
from tests.unit.test_extended_tools import MANILA, RULE, SHARE, SHARE_B, app, share
from tests.unit.test_octavia_ops import run
from tests.unit.test_service_tools import call, history

pytestmark = pytest.mark.anyio

SNAP = "5b000000-0000-0000-0000-000000000001"
NET = "5c000000-0000-0000-0000-000000000001"
SHARE_URL = f"{MANILA}/shares/{SHARE}"
FOREIGN_URL = f"{MANILA}/shares/{SHARE_B}"
SNAP_URL = f"{MANILA}/snapshots/{SNAP}"


@pytest.fixture(autouse=True)
def no_sleep(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(base.time, "sleep", lambda s: None)


def snapshot(share_id: str = SHARE, **extra: Any) -> dict[str, Any]:
    """A snapshot as Manila returns it below microversion 2.17: no project_id."""
    body = {"id": SNAP, "name": "snap", "status": "available", "share_id": share_id, "size": 10}
    return {"snapshot": {**body, **extra}}


def shares(cloud: FakeCloud) -> None:
    cloud.mocker.get(SHARE_URL, json={"share": share()})
    cloud.mocker.get(FOREIGN_URL, json={"share": share(SHARE_B, PROJECT_B)})


def op(operation: str, params: dict[str, Any]) -> dict[str, Any]:
    return {"operation": f"shared-file-system.{operation}", "params": params}


# --------------------------------------------------------------------------- snapshots


async def test_snapshot_owner_comes_from_the_parent_share(fake_cloud: FakeCloud) -> None:
    application = app(fake_cloud)
    shares(fake_cloud)
    fake_cloud.mocker.get(SNAP_URL, json=snapshot())
    args = {"resource": "shared-file-system.share_snapshot", "id": SNAP}
    out = await call(application, "get_resource", args)
    assert not out.is_error, out.payload
    assert out.payload["data"]["item"]["project_id"] == PROJECT_A


async def test_snapshot_of_a_foreign_share_is_refused(fake_cloud: FakeCloud) -> None:
    application = app(fake_cloud, "high")
    shares(fake_cloud)
    fake_cloud.mocker.get(SNAP_URL, json=snapshot(SHARE_B))
    fake_cloud.mocker.delete(SNAP_URL, status_code=202)
    args = {"resource": "shared-file-system.share_snapshot", "id": SNAP}
    out = await call(application, "get_resource", args)
    assert out.payload["error"]["category"] == "scope_denied", out.payload
    out = await run(
        application, "shared-file-system.share_snapshot.delete", {"share_snapshot_id": SNAP}
    )
    assert out.payload["error"]["category"] == "scope_denied", out.payload
    assert not history(fake_cloud, "DELETE")


async def test_snapshot_project_id_wins_when_manila_returns_it(fake_cloud: FakeCloud) -> None:
    application = app(fake_cloud)
    fake_cloud.mocker.get(SNAP_URL, json=snapshot(SHARE, project_id=PROJECT_B))
    args = {"resource": "shared-file-system.share_snapshot", "id": SNAP}
    out = await call(application, "get_resource", args)
    assert out.payload["error"]["category"] == "scope_denied", out.payload
    assert not history(fake_cloud, "GET", f"/shares/{SHARE}")


async def test_snapshot_delete_and_create(fake_cloud: FakeCloud) -> None:
    application = app(fake_cloud, "high")
    shares(fake_cloud)
    fake_cloud.mocker.get(SNAP_URL, json=snapshot())
    fake_cloud.mocker.delete(SNAP_URL, status_code=202)
    out = await run(
        application, "shared-file-system.share_snapshot.delete", {"share_snapshot_id": SNAP}
    )
    assert not out.is_error, out.payload
    assert (out.payload["status"], out.payload["data"]["final"]) == ("accepted", False)
    assert len(history(fake_cloud, "DELETE", SNAP)) == 1

    fake_cloud.mocker.post(f"{MANILA}/snapshots", status_code=202, json=snapshot(status="creating"))
    out = await run(application, "shared-file-system.share_snapshot.create", {"share_id": SHARE})
    assert not out.is_error, out.payload
    assert out.payload["data"]["state"] == "creating"
    out = await run(application, "shared-file-system.share_snapshot.create", {"share_id": SHARE_B})
    assert out.payload["error"]["category"] == "scope_denied", out.payload
    assert len(history(fake_cloud, "POST", "/snapshots")) == 1


# --------------------------------------------------------------------------- shares


CREATE = {"share_protocol": "NFS", "size": 10}


def mock_create(cloud: FakeCloud, *statuses: str) -> None:
    cloud.mocker.post(f"{MANILA}/shares", status_code=202, json={"share": share(status="creating")})
    cloud.mocker.get(SHARE_URL, [{"json": {"share": share(status=s)}} for s in statuses])


async def test_share_from_foreign_sources_is_refused(fake_cloud: FakeCloud) -> None:
    application = app(fake_cloud, "medium")
    shares(fake_cloud)
    fake_cloud.mocker.get(SNAP_URL, json=snapshot(SHARE_B))
    network = {"id": NET, "name": "net", "project_id": PROJECT_B}
    fake_cloud.mocker.get(f"{MANILA}/share-networks/{NET}", json={"share_network": network})
    for extra, kind in (
        ({"snapshot_id": SNAP}, "snapshot"),
        ({"share_network_id": NET}, "network"),
    ):
        out = await run(application, "shared-file-system.share.create", {**CREATE, **extra})
        assert out.payload["error"]["category"] == "scope_denied", (kind, out.payload)
    assert not history(fake_cloud, "POST", f"{MANILA}/shares")


async def test_share_from_own_snapshot_is_created(fake_cloud: FakeCloud) -> None:
    application = app(fake_cloud, "medium")
    fake_cloud.mocker.get(SNAP_URL, json=snapshot())
    mock_create(fake_cloud, "available")
    out = await run(application, "shared-file-system.share.create", {**CREATE, "snapshot_id": SNAP})
    assert not out.is_error, out.payload
    body = json.loads(history(fake_cloud, "POST", f"{MANILA}/shares")[0].text)["share"]
    assert body["snapshot_id"] == SNAP


async def test_share_create_waits_until_available(fake_cloud: FakeCloud) -> None:
    application = app(fake_cloud, "medium")
    mock_create(fake_cloud, "creating", "creating", "available")
    out = await run(application, "shared-file-system.share.create", {**CREATE, "wait": True})
    assert not out.is_error, out.payload
    data = out.payload["data"]
    assert (data["final"], data["state"]) == (True, "available")
    assert out.payload["status"] != "accepted"


async def test_share_create_error_is_a_conflict(fake_cloud: FakeCloud) -> None:
    application = app(fake_cloud, "medium")
    mock_create(fake_cloud, "creating", "error")
    out = await run(application, "shared-file-system.share.create", {**CREATE, "wait": True})
    assert out.payload["error"]["category"] == "conflict", out.payload
    assert out.payload["error"]["details"]["share_id"] == SHARE


async def test_share_create_without_wait_is_accepted(fake_cloud: FakeCloud) -> None:
    application = app(fake_cloud, "medium")
    mock_create(fake_cloud, "creating")
    out = await run(application, "shared-file-system.share.create", CREATE)
    assert out.payload["status"] == "accepted", out.payload
    assert out.payload["data"]["final"] is False


async def test_share_extend_sends_extend_and_waits(fake_cloud: FakeCloud) -> None:
    application = app(fake_cloud, "medium")
    statuses = ["available", "available", "available", "extending", "available"]
    fake_cloud.mocker.get(SHARE_URL, [{"json": {"share": share(status=s)}} for s in statuses])
    fake_cloud.mocker.post(f"{SHARE_URL}/action", status_code=202)
    params = {"share_id": SHARE, "new_size": 20, "wait": True}
    out = await run(application, "shared-file-system.share.extend", params)
    assert not out.is_error, out.payload
    assert out.payload["data"]["final"] is True
    body = json.loads(history(fake_cloud, "POST", "/action")[0].text)
    assert body == {"extend": {"new_size": 20}}


async def test_share_delete_is_accepted_after_confirmation(fake_cloud: FakeCloud) -> None:
    application = app(fake_cloud, "high")
    fake_cloud.mocker.get(SHARE_URL, json={"share": share()})
    fake_cloud.mocker.get(f"{MANILA}/share-access-rules", json={"access_list": []})
    fake_cloud.mocker.get(f"{MANILA}/snapshots/detail", json={"snapshots": []})
    fake_cloud.mocker.delete(SHARE_URL, status_code=202)
    out = await run(application, "shared-file-system.share.delete", {"share_id": SHARE})
    assert not out.is_error, out.payload
    assert (out.payload["status"], out.payload["data"]["state"]) == ("accepted", "deleting")
    assert len(history(fake_cloud, "DELETE", SHARE)) == 1


async def test_foreign_share_cannot_be_deleted(fake_cloud: FakeCloud) -> None:
    application = app(fake_cloud, "high")
    shares(fake_cloud)
    out = await run(application, "shared-file-system.share.delete", {"share_id": SHARE_B})
    assert out.payload["error"]["category"] == "scope_denied", out.payload
    assert not history(fake_cloud, "DELETE")


async def test_export_locations_hide_admin_paths(fake_cloud: FakeCloud) -> None:
    application = app(fake_cloud)
    fake_cloud.mocker.get(SHARE_URL, json={"share": share()})
    locations = [
        {"id": "e1", "path": "10.0.0.5:/share", "is_admin_only": False, "preferred": True},
        {"id": "e2", "path": "192.168.99.5:/admin-only", "is_admin_only": True},
    ]
    fake_cloud.mocker.get(f"{SHARE_URL}/export_locations", json={"export_locations": locations})
    args = {"resource": "shared-file-system.export_location", "parent_id": SHARE}
    out = await call(application, "list_resources", args)
    assert not out.is_error, out.payload
    assert [i["id"] for i in out.payload["data"]["items"]] == ["e1"]
    assert "admin-only" not in out.text


# --------------------------------------------------------------------------- access rules


def rule(share_id: str = SHARE) -> dict[str, Any]:
    body = {"id": RULE, "share_id": share_id, "access_type": "ip", "access_level": "ro"}
    return {"access": {**body, "access_to": "198.51.100.7", "state": "active"}}


async def test_revoke_preview_refuses_a_rule_of_another_share(fake_cloud: FakeCloud) -> None:
    application = app(fake_cloud, "high")
    fake_cloud.mocker.get(SHARE_URL, json={"share": share()})
    fake_cloud.mocker.get(f"{MANILA}/share-access-rules/{RULE}", json=rule(SHARE_B))
    params = {"share_id": SHARE, "access_rule_id": RULE}
    out = await call(application, "execute_service_operation", op("access_rule.delete", params))
    assert out.payload["error"]["category"] == "not_found", out.payload
    assert "198.51.100.7" not in out.text
    assert not history(fake_cloud, "POST", "/action")


async def test_revoke_runs_after_confirmation(fake_cloud: FakeCloud) -> None:
    application = app(fake_cloud, "high")
    fake_cloud.mocker.get(SHARE_URL, json={"share": share()})
    fake_cloud.mocker.get(f"{MANILA}/share-access-rules/{RULE}", json=rule())
    fake_cloud.mocker.post(f"{SHARE_URL}/action", status_code=202)
    params = {"share_id": SHARE, "access_rule_id": RULE}
    preview = await call(application, "execute_service_operation", op("access_rule.delete", params))
    assert preview.payload["preview"]["dependencies"] == ["revokes ip 198.51.100.7 (ro)"]
    out = await run(application, "shared-file-system.access_rule.delete", params)
    assert not out.is_error, out.payload
    body = json.loads(history(fake_cloud, "POST", "/action")[0].text)
    assert body == {"deny_access": {"access_id": RULE}}


async def test_grant_runs_after_confirmation(fake_cloud: FakeCloud) -> None:
    application = app(fake_cloud, "high")
    fake_cloud.mocker.get(SHARE_URL, json={"share": share()})
    fake_cloud.mocker.get(f"{MANILA}/share-access-rules", json={"access_list": []})
    fake_cloud.mocker.post(
        f"{SHARE_URL}/action",
        status_code=200,
        json={"access": {**rule()["access"], "state": "queued_to_apply"}},
    )
    params = {"share_id": SHARE, "access_type": "ip", "access_to": "198.51.100.0/24"}
    out = await run(application, "shared-file-system.access_rule.create", params)
    assert not out.is_error, out.payload
    data = out.payload["data"]
    assert (out.payload["status"], data["state"]) == ("accepted", "queued_to_apply")
    body = json.loads(history(fake_cloud, "POST", "/action")[0].text)
    assert body["allow_access"]["access_to"] == "198.51.100.0/24"
    assert body["allow_access"]["access_level"] == "ro"


async def test_grant_rejects_a_bad_ip(fake_cloud: FakeCloud) -> None:
    application = app(fake_cloud, "high")
    params = {"share_id": SHARE, "access_type": "ip", "access_to": "not-an-ip"}
    out = await call(application, "execute_service_operation", op("access_rule.create", params))
    assert out.payload["error"]["category"] == "invalid_argument", out.payload
