"""Aodh, Watcher, CloudKitty, Zun and Blazar through the MCP tools, checked on the wire."""

from __future__ import annotations

from typing import Any
from urllib.parse import parse_qsl, urlsplit

import pytest

from tests.conftest import PROJECT_A, PROJECT_B, SERVICES, FakeCloud
from tests.unit.test_service_tools import app_for, call

pytestmark = pytest.mark.anyio

AODH = SERVICES["alarming"]
WATCHER = SERVICES["infra-optim"]
CK = SERVICES["rating"]
ZUN = SERVICES["container"]
BLAZAR = SERVICES["reservation"]
ALARM = "a1a00000-0000-0000-0000-000000000001"
PLAN = "a9000000-0000-0000-0000-000000000001"
CONTAINER = "c0c00000-0000-0000-0000-000000000001"
LEASE = "1ea50000-0000-0000-0000-000000000001"


def _ver(href: str, vid: str) -> dict[str, Any]:
    return {"id": vid, "status": "CURRENT", "links": [{"rel": "self", "href": href}]}


def rest_versions(cloud: FakeCloud, *, ck_versions: tuple[int, ...] = (1, 2)) -> None:
    m = cloud.mocker
    m.get(f"{AODH}/", json={"versions": {"values": [_ver(f"{AODH}/v2", "v2")]}})
    m.get(f"{WATCHER}/", json={"versions": [_ver(f"{WATCHER}/v1", "v1")]})
    m.get(f"{CK}/", json={"versions": [_ver(f"{CK}/v{n}", f"v{n}") for n in ck_versions]})
    for versioned, vid in ((ZUN, "v1"), (BLAZAR, "v1.0")):
        root = versioned.rsplit("/", 1)[0]
        m.get(f"{root}/", json={"versions": [_ver(versioned, vid)]})
        m.get(versioned, json={"version": _ver(versioned, vid)})


def app(cloud: FakeCloud, max_risk: str = "read") -> Any:
    application = app_for(cloud, max_risk)
    rest_versions(cloud)
    return application


def sent(cloud: FakeCloud, method: str, path: str) -> list[Any]:
    return [r for r in cloud.mocker.request_history if r.method == method and r.path == path]


def pairs(request: Any) -> list[tuple[str, str]]:
    return parse_qsl(urlsplit(request.url).query)


def present(item: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in item.items() if v is not None}


async def confirm(application: Any, args: dict[str, Any]) -> Any:
    """Run an operation; a high-risk one is previewed first and confirmed with its token."""
    first = await call(application, "execute_service_operation", args)
    if first.is_error or first.payload.get("status") != "preview":
        return first
    token = first.payload["confirmation"]["token"]
    return await call(
        application, "execute_service_operation", {**args, "confirmation_token": token}
    )


# --------------------------------------------------------------------------- aodh


def alarm(project: str = PROJECT_A, **extra: Any) -> dict[str, Any]:
    return {
        "alarm_id": ALARM,
        "name": "cpu-high",
        "type": "gnocchi_aggregation_by_resources_threshold",
        "state": "alarm",
        "severity": "critical",
        "enabled": True,
        "project_id": project,
        "alarm_actions": ["https://hooks.example.org/scale?token=S3CR3T"],
        "ok_actions": ["trust+https://user:pw@heat.example.org/x"],
        "gnocchi_aggregation_by_resources_threshold_rule": {"query": "q"},
        **extra,
    }


async def test_alarms_are_pinned_filtered_and_hide_actions(fake_cloud: FakeCloud) -> None:
    application = app(fake_cloud)
    fake_cloud.mocker.get(f"{AODH}/v2/alarms", json=[alarm()])
    out = await call(
        application,
        "list_resources",
        {"resource": "alarm.alarm", "filters": {"state": "alarm", "enabled": True}},
    )
    assert not out.is_error, out.payload
    item = out.payload["data"]["items"][0]
    assert item["id"] == ALARM
    assert item["state"] == "alarm"
    for leaked in ("S3CR3T", "user:pw", "_rule", "alarm_actions"):
        assert leaked not in out.text
    q = pairs(sent(fake_cloud, "GET", "/v2/alarms")[-1])
    triples = list(zip(q[0::3], q[1::3], q[2::3], strict=False))
    clauses = {(f[1], v[1]) for f, o, v in triples if f[0] == "q.field" and o == ("q.op", "eq")}
    assert {("state", "alarm"), ("enabled", "true"), ("project_id", PROJECT_A)} <= clauses
    assert ("limit", str(int(dict(q)["limit"]))) in q


async def test_alarm_pages_carry_the_alarm_id_as_marker(fake_cloud: FakeCloud) -> None:
    application = app(fake_cloud)
    many = [alarm(alarm_id=f"a1a00000-0000-0000-0000-00000000000{i}") for i in range(1, 4)]
    fake_cloud.mocker.get(f"{AODH}/v2/alarms", json=many)
    out = await call(application, "list_resources", {"resource": "alarm.alarm", "limit": 2})
    assert out.payload["data"]["next_marker"] == many[1]["alarm_id"]


async def test_alarm_history_hides_details_and_checks_the_project(fake_cloud: FakeCloud) -> None:
    application = app(fake_cloud)
    fake_cloud.mocker.get(f"{AODH}/v2/alarms/{ALARM}", json=alarm())
    fake_cloud.mocker.get(
        f"{AODH}/v2/alarms/{ALARM}/history",
        json=[{"event_id": "e1", "type": "state transition", "detail": '{"token": "S3CR3T"}'}],
    )
    out = await call(
        application, "list_resources", {"resource": "alarm.alarm_history", "parent_id": ALARM}
    )
    assert not out.is_error, out.payload
    assert [present(i) for i in out.payload["data"]["items"]] == [
        {"id": "e1", "type": "state transition"}
    ]
    assert "S3CR3T" not in out.text

    fake_cloud.mocker.get(f"{AODH}/v2/alarms/{ALARM}", json=alarm(PROJECT_B))
    foreign = await call(
        application, "list_resources", {"resource": "alarm.alarm_history", "parent_id": ALARM}
    )
    assert foreign.payload["error"]["category"] == "scope_denied"


async def test_alarm_delete_runs_after_confirmation(fake_cloud: FakeCloud) -> None:
    application = app(fake_cloud, "high")
    fake_cloud.mocker.get(f"{AODH}/v2/alarms/{ALARM}", json=alarm())
    fake_cloud.mocker.delete(f"{AODH}/v2/alarms/{ALARM}", status_code=204)
    args = {"operation": "alarm.alarm.delete", "params": {"alarm_id": ALARM}}
    out = await confirm(application, args)
    assert not out.is_error, out.payload
    assert len(sent(fake_cloud, "DELETE", f"/v2/alarms/{ALARM}")) == 1


async def test_foreign_alarm_is_refused_before_preview(fake_cloud: FakeCloud) -> None:
    application = app(fake_cloud, "high")
    fake_cloud.mocker.get(f"{AODH}/v2/alarms/{ALARM}", json=alarm(PROJECT_B))
    out = await call(
        application,
        "execute_service_operation",
        {"operation": "alarm.alarm.delete", "params": {"alarm_id": ALARM}},
    )
    assert out.payload["error"]["category"] == "scope_denied"
    assert not sent(fake_cloud, "DELETE", f"/v2/alarms/{ALARM}")


# --------------------------------------------------------------------------- watcher


async def test_watcher_sends_its_microversion_and_reports_uuids(fake_cloud: FakeCloud) -> None:
    application = app(fake_cloud)
    fake_cloud.mocker.get(
        f"{WATCHER}/v1/audits",
        json={"audits": [{"uuid": "u1", "name": "nightly", "state": "SUCCEEDED", "scope": []}]},
    )
    out = await call(
        application,
        "list_resources",
        {"resource": "resource-optimization.audit", "filters": {"goal": "server_consolidation"}},
    )
    assert not out.is_error, out.payload
    assert out.payload["data"]["items"][0]["id"] == "u1"
    request = sent(fake_cloud, "GET", "/v1/audits")[-1]
    assert request.headers["OpenStack-API-Version"] == "infra-optim 1.0"
    assert ("goal", "server_consolidation") in pairs(request)


async def test_cancelling_a_running_plan_patches_the_state(fake_cloud: FakeCloud) -> None:
    application = app(fake_cloud, "high")
    fake_cloud.mocker.get(
        f"{WATCHER}/v1/action_plans/{PLAN}", json={"uuid": PLAN, "state": "ONGOING"}
    )
    fake_cloud.mocker.patch(
        f"{WATCHER}/v1/action_plans/{PLAN}", json={"uuid": PLAN, "state": "CANCELLING"}
    )
    args = {
        "operation": "resource-optimization.action_plan.cancel",
        "params": {"action_plan_id": PLAN},
    }
    dry = await call(application, "execute_service_operation", {**args, "dry_run": True})
    assert any("running" in d for d in dry.payload["preview"]["dependencies"])
    assert not sent(fake_cloud, "PATCH", f"/v1/action_plans/{PLAN}")
    out = await confirm(application, args)
    assert not out.is_error, out.payload
    patch = sent(fake_cloud, "PATCH", f"/v1/action_plans/{PLAN}")[-1]
    assert patch.json() == [{"op": "replace", "path": "/state", "value": "CANCELLING"}]
    assert out.payload["data"]["state"] == "CANCELLING"


async def test_a_finished_plan_is_not_cancelled(fake_cloud: FakeCloud) -> None:
    application = app(fake_cloud, "high")
    fake_cloud.mocker.get(
        f"{WATCHER}/v1/action_plans/{PLAN}", json={"uuid": PLAN, "state": "SUCCEEDED"}
    )
    args = {
        "operation": "resource-optimization.action_plan.cancel",
        "params": {"action_plan_id": PLAN},
    }
    out = await confirm(application, args)
    assert out.payload["error"]["category"] == "conflict"
    assert not sent(fake_cloud, "PATCH", f"/v1/action_plans/{PLAN}")


# --------------------------------------------------------------------------- cloudkitty


async def test_cost_summary_is_pinned_to_the_project(fake_cloud: FakeCloud) -> None:
    application = app(fake_cloud)
    fake_cloud.mocker.get(
        f"{CK}/v2/summary",
        json={
            "total": 2,
            "columns": ["begin", "end", "qty", "rate", "type"],
            "results": [
                ["2026-12-01T00:00:00+00:00", "2026-12-09T00:00:00+00:00", 10.0, 1.5, "instance"],
                ["2026-12-01T00:00:00+00:00", "2026-12-09T00:00:00+00:00", 3.0, 0.2, "volume"],
            ],
        },
    )
    out = await call(
        application,
        "list_resources",
        {
            "resource": "rating.summary",
            "filters": {"begin": "2026-12-01T00:00:00Z", "groupby": ["type"]},
        },
    )
    assert not out.is_error, out.payload
    assert present(out.payload["data"]["items"][1]) == {
        "begin": "2026-12-01T00:00:00+00:00",
        "end": "2026-12-09T00:00:00+00:00",
        "qty": 3.0,
        "rate": 0.2,
        "type": "volume",
    }
    q = pairs(sent(fake_cloud, "GET", "/v2/summary")[-1])
    assert ("filters", f"project_id:{PROJECT_A}") in q
    assert ("groupby", "type") in q
    assert ("begin", "2026-12-01T00:00:00+00:00") in q


async def test_a_missing_api_version_is_reported_not_substituted(fake_cloud: FakeCloud) -> None:
    application = app_for(fake_cloud)
    rest_versions(fake_cloud, ck_versions=(1,))
    out = await call(application, "list_resources", {"resource": "rating.summary"})
    assert out.payload["error"]["category"] == "unsupported", out.payload
    assert not sent(fake_cloud, "GET", "/v1/summary")


async def test_rating_modules_map_hyphenated_fields(fake_cloud: FakeCloud) -> None:
    application = app(fake_cloud)
    fake_cloud.mocker.get(
        f"{CK}/v1/rating/modules",
        json={"modules": [{"module_id": "hashmap", "enabled": True, "hot-config": True}]},
    )
    out = await call(application, "list_resources", {"resource": "rating.module"})
    assert [present(i) for i in out.payload["data"]["items"]] == [
        {"id": "hashmap", "enabled": True, "hot_config": True}
    ]


# --------------------------------------------------------------------------- zun


def container(project: str = PROJECT_A) -> dict[str, Any]:
    return {
        "uuid": CONTAINER,
        "name": "web",
        "image": "nginx",
        "status": "Running",
        "project_id": project,
        "environment": {"DB_PASSWORD": "hunter2"},
        "command": ["sh", "-c", "curl -H 'X-Token: T0K3N' x"],
        "labels": {"secret": "L4BEL"},
        "registry_id": "reg-1",
    }


async def test_containers_hide_environment_and_commands(fake_cloud: FakeCloud) -> None:
    application = app(fake_cloud)
    fake_cloud.mocker.get(f"{ZUN}/containers/", json={"containers": [container()], "next": None})
    out = await call(
        application,
        "list_resources",
        {"resource": "application-container.container", "filters": {"status": "Running"}},
    )
    assert not out.is_error, out.payload
    assert out.payload["data"]["items"][0]["id"] == CONTAINER
    for leaked in ("hunter2", "T0K3N", "L4BEL", "reg-1"):
        assert leaked not in out.text
    request = sent(fake_cloud, "GET", "/container/v1/containers/")[-1]
    assert request.headers["OpenStack-API-Version"] == "container 1.1"
    assert ("status", "Running") in pairs(request)
    assert "all_projects" not in dict(pairs(request))


async def test_stopping_a_container_posts_the_action(fake_cloud: FakeCloud) -> None:
    application = app(fake_cloud, "high")
    fake_cloud.mocker.get(f"{ZUN}/containers/{CONTAINER}", json=container())
    fake_cloud.mocker.post(f"{ZUN}/containers/{CONTAINER}/stop", status_code=202)
    args = {
        "operation": "application-container.container.stop",
        "params": {"container_id": CONTAINER},
    }
    out = await confirm(application, args)
    assert not out.is_error, out.payload
    assert len(sent(fake_cloud, "POST", f"/container/v1/containers/{CONTAINER}/stop")) == 1


async def test_foreign_container_is_refused(fake_cloud: FakeCloud) -> None:
    application = app(fake_cloud, "high")
    fake_cloud.mocker.get(f"{ZUN}/containers/{CONTAINER}", json=container(PROJECT_B))
    out = await call(
        application,
        "execute_service_operation",
        {
            "operation": "application-container.container.delete",
            "params": {"container_id": CONTAINER},
        },
    )
    assert out.payload["error"]["category"] == "scope_denied"


# --------------------------------------------------------------------------- blazar


def lease(project: str = PROJECT_A, **extra: Any) -> dict[str, Any]:
    return {
        "id": LEASE,
        "name": "gpu-week",
        "status": "ACTIVE",
        "project_id": project,
        "trust_id": "TRU5T",
        "events": [{"event_type": "start_lease"}],
        "reservations": [
            {
                "id": "r1",
                "resource_type": "physical:host",
                "status": "active",
                "hypervisor_properties": "[]",
            }
        ],
        **extra,
    }


async def test_leases_of_other_projects_are_filtered_out(fake_cloud: FakeCloud) -> None:
    application = app(fake_cloud)
    other = lease(PROJECT_B, id="1ea50000-0000-0000-0000-000000000002", name="theirs")
    fake_cloud.mocker.get(f"{BLAZAR}/leases", json={"leases": [lease(), other]})
    out = await call(application, "list_resources", {"resource": "reservation.lease"})
    assert not out.is_error, out.payload
    items = out.payload["data"]["items"]
    assert [i["name"] for i in items] == ["gpu-week"]
    assert items[0]["reservations"] == [
        {"id": "r1", "resource_type": "physical:host", "status": "active"}
    ]
    assert "TRU5T" not in out.text
    request = sent(fake_cloud, "GET", "/reservation/v1/leases")[-1]
    assert request.headers["OpenStack-API-Version"] == "reservation 1.0"


async def test_deleting_an_active_lease_warns(fake_cloud: FakeCloud) -> None:
    application = app(fake_cloud, "high")
    fake_cloud.mocker.get(f"{BLAZAR}/leases/{LEASE}", json={"lease": lease()})
    out = await call(
        application,
        "execute_service_operation",
        {"operation": "reservation.lease.delete", "params": {"lease_id": LEASE}},
    )
    assert out.payload["status"] == "preview", out.payload
    assert any("active" in d for d in out.payload["preview"]["dependencies"])
