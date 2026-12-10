"""Designate operations: zone membership, ownership, previews and the requests sent."""

from __future__ import annotations

import json
from typing import Any

import pytest

from tests.conftest import PROJECT_B, FakeCloud
from tests.unit.test_extended_tools import DESIGNATE, RS, ZONE, app, recordset, zone
from tests.unit.test_octavia_ops import run
from tests.unit.test_service_tools import call, history

pytestmark = pytest.mark.anyio

ZONE_URL = f"{DESIGNATE}/zones/{ZONE}"
RS_URL = f"{ZONE_URL}/recordsets/{RS}"


def recordsets(*items: dict[str, Any]) -> dict[str, Any]:
    return {
        "json": {"recordsets": list(items), "links": {}, "metadata": {"total_count": len(items)}}
    }


def create_args(name: str, **extra: Any) -> dict[str, Any]:
    return {"zone_id": ZONE, "name": name, "type": "A", "records": ["192.0.2.1"], **extra}


def mock_create(cloud: FakeCloud, name: str) -> None:
    cloud.mocker.get(ZONE_URL, json=zone())
    cloud.mocker.get(f"{ZONE_URL}/recordsets", **recordsets())
    cloud.mocker.post(
        f"{ZONE_URL}/recordsets",
        status_code=202,
        json=recordset(name=name, status="PENDING"),
    )


# ------------------------------------------------------------------------------- zones


async def test_zone_create_is_primary_and_pending(fake_cloud: FakeCloud) -> None:
    application = app(fake_cloud, "medium")
    fake_cloud.mocker.post(
        f"{DESIGNATE}/zones", status_code=202, json={**zone(), "status": "PENDING"}
    )
    out = await run(
        application,
        "dns.zone.create",
        {"name": "example.org.", "email": "dns@example.org", "ttl": 600},
    )
    assert out.payload["status"] == "accepted", out.payload
    assert out.payload["data"]["state"] == "PENDING"
    (request,) = history(fake_cloud, "POST", "/zones")
    sent = json.loads(request.body)
    assert sent == {
        "type": "PRIMARY",
        "name": "example.org.",
        "email": "dns@example.org",
        "ttl": 600,
    }


@pytest.mark.parametrize("name", ["example.org", "exa mple.org.", "-x.example.org."])
async def test_zone_name_must_be_a_fqdn(fake_cloud: FakeCloud, name: str) -> None:
    application = app(fake_cloud, "medium")
    out = await run(application, "dns.zone.create", {"name": name, "email": "dns@example.org"})
    assert out.payload["error"]["category"] == "invalid_argument", out.payload
    assert not history(fake_cloud, "POST", DESIGNATE)


async def test_zone_delete_preview_counts_record_sets(fake_cloud: FakeCloud) -> None:
    application = app(fake_cloud, "high")
    fake_cloud.mocker.get(ZONE_URL, json=zone())
    fake_cloud.mocker.get(f"{ZONE_URL}/recordsets", **recordsets(recordset(), recordset()))
    out = await call(
        application,
        "execute_service_operation",
        {"operation": "dns.zone.delete", "params": {"zone_id": ZONE}},
    )
    assert out.payload["status"] == "preview", out.payload
    preview = out.payload["preview"]
    assert preview["targets"][0]["id"] == ZONE
    assert "2 record set(s), including the SOA and NS sets" in preview["dependencies"]
    assert "status: ACTIVE" in preview["dependencies"]
    assert not history(fake_cloud, "DELETE", DESIGNATE)


async def test_zone_delete_sends_delete(fake_cloud: FakeCloud) -> None:
    application = app(fake_cloud, "high")
    fake_cloud.mocker.get(ZONE_URL, json=zone())
    fake_cloud.mocker.get(f"{ZONE_URL}/recordsets", **recordsets())
    fake_cloud.mocker.delete(ZONE_URL, status_code=202, json={**zone(), "status": "PENDING"})
    out = await run(application, "dns.zone.delete", {"zone_id": ZONE})
    assert out.payload["status"] == "accepted", out.payload
    assert out.payload["data"]["state"] == "PENDING"
    assert len(history(fake_cloud, "DELETE", f"/zones/{ZONE}")) == 1


async def test_foreign_zone_delete_is_refused(fake_cloud: FakeCloud) -> None:
    application = app(fake_cloud, "high")
    fake_cloud.mocker.get(ZONE_URL, json=zone(PROJECT_B))
    out = await call(
        application,
        "execute_service_operation",
        {"operation": "dns.zone.delete", "params": {"zone_id": ZONE}},
    )
    assert out.payload["error"]["category"] == "scope_denied", out.payload
    assert not history(fake_cloud, "GET", "/recordsets")
    assert not history(fake_cloud, "DELETE", DESIGNATE)


# ------------------------------------------------------------------------------- record sets


@pytest.mark.parametrize("name", ["www.example.org.", "example.org.", "WWW.Example.ORG."])
async def test_record_inside_zone_is_created(fake_cloud: FakeCloud, name: str) -> None:
    application = app(fake_cloud, "medium")
    mock_create(fake_cloud, name)
    out = await run(application, "dns.recordset.create", create_args(name, ttl=60))
    assert out.payload["status"] == "accepted", out.payload
    assert out.payload["data"]["detail"] == {"type": "A", "records": ["192.0.2.1"]}
    (request,) = history(fake_cloud, "POST", "/recordsets")
    assert json.loads(request.body) == {
        "name": name,
        "type": "A",
        "records": ["192.0.2.1"],
        "ttl": 60,
    }


@pytest.mark.parametrize("name", ["badexample.org.", "www.example.org.evil.", "org."])
async def test_record_beside_zone_is_refused(fake_cloud: FakeCloud, name: str) -> None:
    application = app(fake_cloud, "medium")
    mock_create(fake_cloud, name)
    out = await run(application, "dns.recordset.create", create_args(name))
    assert out.payload["error"]["category"] == "invalid_argument", out.payload
    assert "not inside zone" in out.payload["error"]["message"]
    assert not history(fake_cloud, "POST", DESIGNATE)


async def test_record_in_foreign_zone_is_refused(fake_cloud: FakeCloud) -> None:
    application = app(fake_cloud, "medium")
    fake_cloud.mocker.get(ZONE_URL, json=zone(PROJECT_B))
    out = await run(application, "dns.recordset.create", create_args("www.example.org."))
    assert out.payload["error"]["category"] == "scope_denied", out.payload
    assert not history(fake_cloud, "POST", DESIGNATE)


@pytest.mark.parametrize("record", ["", "a\nb", "a\x00", "a\x7f", "x" * 1025])
async def test_unprintable_records_are_refused(fake_cloud: FakeCloud, record: str) -> None:
    application = app(fake_cloud, "medium")
    out = await run(
        application, "dns.recordset.create", create_args("www.example.org.", records=[record])
    )
    assert out.payload["error"]["category"] == "invalid_argument", out.payload
    assert not history(fake_cloud, "GET", "/zones")


async def test_create_preview_shows_an_existing_set(fake_cloud: FakeCloud) -> None:
    application = app(fake_cloud, "medium")
    fake_cloud.mocker.get(ZONE_URL, json=zone())
    existing = recordset(records=["192.0.2.9", "192.0.2.10"])
    fake_cloud.mocker.get(f"{ZONE_URL}/recordsets", **recordsets(existing))
    out = await call(
        application,
        "execute_service_operation",
        {
            "operation": "dns.recordset.create",
            "params": create_args("www.example.org."),
            "dry_run": True,
        },
    )
    assert out.payload["status"] == "preview", out.payload
    preview = out.payload["preview"]
    assert preview["targets"][0]["id"] == ZONE
    assert preview["dependencies"] == [
        "already exists: www.example.org. A -> 192.0.2.9, 192.0.2.10"
    ]
    (listing,) = history(fake_cloud, "GET", "/recordsets")
    assert listing.qs == {"name": ["www.example.org."], "type": ["a"]}
    assert not history(fake_cloud, "POST", DESIGNATE)


async def test_record_update_sends_put_to_the_set(fake_cloud: FakeCloud) -> None:
    application = app(fake_cloud, "high")
    fake_cloud.mocker.get(ZONE_URL, json=zone())
    fake_cloud.mocker.get(RS_URL, json=recordset())
    fake_cloud.mocker.put(
        RS_URL, status_code=202, json=recordset(records=["198.51.100.7"], status="PENDING")
    )
    out = await run(
        application,
        "dns.recordset.update",
        {"zone_id": ZONE, "recordset_id": RS, "records": ["198.51.100.7"], "ttl": 120},
    )
    assert out.payload["status"] == "accepted", out.payload
    assert out.payload["data"]["detail"] == {"records": ["198.51.100.7"]}
    (request,) = history(fake_cloud, "PUT", f"/recordsets/{RS}")
    sent = json.loads(request.body)
    assert sent["records"] == ["198.51.100.7"]
    assert sent["ttl"] == 120
    assert "zone_id" not in sent
    assert "recordset_id" not in sent


async def test_record_delete_preview_shows_current_records(fake_cloud: FakeCloud) -> None:
    application = app(fake_cloud, "high")
    fake_cloud.mocker.get(ZONE_URL, json=zone())
    fake_cloud.mocker.get(RS_URL, json=recordset())
    out = await call(
        application,
        "execute_service_operation",
        {"operation": "dns.recordset.delete", "params": {"zone_id": ZONE, "recordset_id": RS}},
    )
    assert out.payload["status"] == "preview", out.payload
    preview = out.payload["preview"]
    assert preview["targets"][0] == {
        **preview["targets"][0],
        "type": "dns.recordset",
        "id": RS,
        "name": "www.example.org. A",
    }
    assert preview["dependencies"] == ["current: www.example.org. A -> 192.0.2.1 (TTL 300)"]
    assert not history(fake_cloud, "DELETE", DESIGNATE)


async def test_record_delete_sends_delete(fake_cloud: FakeCloud) -> None:
    application = app(fake_cloud, "high")
    fake_cloud.mocker.get(ZONE_URL, json=zone())
    fake_cloud.mocker.get(RS_URL, json=recordset())
    fake_cloud.mocker.delete(RS_URL, status_code=202, json=recordset(status="PENDING"))
    out = await run(application, "dns.recordset.delete", {"zone_id": ZONE, "recordset_id": RS})
    assert out.payload["status"] == "accepted", out.payload
    assert out.payload["data"]["resource_id"] == RS
    assert len(history(fake_cloud, "DELETE", f"/recordsets/{RS}")) == 1


async def test_record_delete_in_foreign_zone_is_refused(fake_cloud: FakeCloud) -> None:
    application = app(fake_cloud, "high")
    fake_cloud.mocker.get(ZONE_URL, json=zone(PROJECT_B))
    out = await call(
        application,
        "execute_service_operation",
        {"operation": "dns.recordset.delete", "params": {"zone_id": ZONE, "recordset_id": RS}},
    )
    assert out.payload["error"]["category"] == "scope_denied", out.payload
    assert not history(fake_cloud, "GET", f"/recordsets/{RS}")
    assert not history(fake_cloud, "DELETE", DESIGNATE)


async def test_recordset_get_keeps_its_zone(fake_cloud: FakeCloud) -> None:
    application = app(fake_cloud)
    fake_cloud.mocker.get(ZONE_URL, json=zone())
    fake_cloud.mocker.get(RS_URL, json=recordset())
    out = await call(
        application,
        "get_resource",
        {"resource": "dns.recordset", "id": RS, "parent_id": ZONE},
    )
    assert out.payload["data"]["item"]["zone_id"] == ZONE, out.payload


async def test_recordset_get_needs_its_zone(fake_cloud: FakeCloud) -> None:
    application = app(fake_cloud)
    out = await call(application, "get_resource", {"resource": "dns.recordset", "id": RS})
    assert out.payload["error"]["category"] == "invalid_argument", out.payload
    assert "zone_id" in out.payload["error"]["message"]
    assert not history(fake_cloud, "GET", "/zones")


async def test_zone_get_takes_no_parent(fake_cloud: FakeCloud) -> None:
    application = app(fake_cloud)
    out = await call(
        application, "get_resource", {"resource": "dns.zone", "id": ZONE, "parent_id": ZONE}
    )
    assert out.payload["error"]["category"] == "invalid_argument", out.payload
    assert not history(fake_cloud, "GET", "/zones")


async def test_recordset_get_in_foreign_zone_is_refused(fake_cloud: FakeCloud) -> None:
    application = app(fake_cloud)
    fake_cloud.mocker.get(ZONE_URL, json=zone(PROJECT_B))
    out = await call(
        application, "get_resource", {"resource": "dns.recordset", "id": RS, "parent_id": ZONE}
    )
    assert out.payload["error"]["category"] == "scope_denied", out.payload
    assert not history(fake_cloud, "GET", f"/recordsets/{RS}")
