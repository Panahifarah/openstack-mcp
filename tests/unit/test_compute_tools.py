"""Nova tools against fake Nova responses (real openstacksdk, mocked HTTP)."""

from __future__ import annotations

from typing import Any

import pytest

from openstack_mcp.app import Application, build_application
from tests.conftest import PROJECT_A, PROJECT_B, FakeCloud, make_settings

pytestmark = pytest.mark.anyio

NOVA = "https://nova.example.com/v2.1"
SERVER_ID = "11111111-2222-3333-4444-555555555555"
OTHER_ID = "99999999-2222-3333-4444-555555555555"
VOLUME_ID = "aaaaaaaa-2222-3333-4444-555555555555"


def server(sid: str = SERVER_ID, project: str = PROJECT_A, **extra: Any) -> dict[str, Any]:
    body = {
        "id": sid,
        "name": f"vm-{sid[:4]}",
        "status": "ACTIVE",
        "tenant_id": project,
        "user_id": "u" * 32,
        "flavor": {"original_name": "m1.small", "vcpus": 1, "ram": 2048, "disk": 20},
        "image": {"id": "img"},
        "addresses": {"private": [{"addr": "10.0.0.5", "version": 4, "OS-EXT-IPS:type": "fixed"}]},
        "os-extended-volumes:volumes_attached": [{"id": VOLUME_ID, "delete_on_termination": False}],
        "adminPass": "must-never-leak",
        "OS-EXT-SRV-ATTR:user_data": "c2VjcmV0",
        "metadata": {},
        "links": [],
    }
    body.update(extra)
    return body


def install_nova(cloud: FakeCloud) -> None:
    version = {
        "version": {
            "id": "v2.1",
            "status": "CURRENT",
            "version": "2.96",
            "min_version": "2.1",
            "links": [{"rel": "self", "href": f"{NOVA}/"}],
        }
    }
    cloud.mocker.get(NOVA, json=version)
    cloud.mocker.get(f"{NOVA}/", json=version)
    cloud.mocker.get(f"{NOVA}/servers/{SERVER_ID}", json={"server": server()})
    cloud.mocker.get(
        f"{NOVA}/servers/{OTHER_ID}", json={"server": server(OTHER_ID, project=PROJECT_B)}
    )


def app_for(cloud: FakeCloud, max_risk: str = "read", **profile: Any) -> Application:
    policy = {"read_only": max_risk == "read", "max_risk": max_risk}
    settings = make_settings(clouds=[{"name": "test", "policy": policy, **profile}])
    install_nova(cloud)
    return build_application(settings, connection_factory=cloud.connection_factory)


def sent(cloud: FakeCloud, method: str) -> list[Any]:
    return [r for r in cloud.mocker.request_history if r.method == method]


async def call(app: Application, tool: str, args: dict[str, Any]) -> Any:
    return await app.executor.call(app.catalog.specs[tool], args)


# --------------------------------------------------------------------------- reads


async def test_list_servers_is_bounded_and_allowlisted(fake_cloud: FakeCloud) -> None:
    app = app_for(fake_cloud)
    servers = [server(f"{i:08d}-2222-3333-4444-555555555555") for i in range(3)]
    fake_cloud.mocker.get(f"{NOVA}/servers/detail", json={"servers": servers})
    out = await call(app, "list_servers", {"limit": 2, "status": "ACTIVE"})
    assert not out.is_error, out.payload
    data = out.payload["data"]
    assert data["count"] == 2
    assert data["complete"] is False
    assert data["next_marker"] == servers[1]["id"]
    item = data["items"][0]
    assert item["project_id"] == PROJECT_A
    assert item["attached_volumes"][0]["id"] == VOLUME_ID
    assert "must-never-leak" not in out.text
    assert "c2VjcmV0" not in out.text
    query = fake_cloud.mocker.request_history[-1].qs
    assert query["limit"] == ["3"]
    assert query["status"] == ["active"]  # requests-mock lowercases query values


async def test_unknown_filter_is_rejected(fake_cloud: FakeCloud) -> None:
    app = app_for(fake_cloud)
    out = await call(app, "list_servers", {"all_projects": True})
    assert out.is_error
    assert out.payload["error"]["category"] == "invalid_argument"


async def test_get_server_in_other_project_is_denied(fake_cloud: FakeCloud) -> None:
    app = app_for(fake_cloud)
    out = await call(app, "get_server", {"server_id": OTHER_ID})
    assert out.is_error
    assert out.payload["error"]["category"] == "scope_denied"
    own = await call(app, "get_server", {"server_id": SERVER_ID})
    assert own.payload["data"]["name"] == "vm-1111"


async def test_generic_list_requires_parent(fake_cloud: FakeCloud) -> None:
    app = app_for(fake_cloud)
    out = await call(app, "list_resources", {"resource": "compute.server_interface"})
    assert out.payload["error"]["category"] == "invalid_argument"
    fake_cloud.mocker.get(
        f"{NOVA}/servers/{SERVER_ID}/os-interface",
        json={"interfaceAttachments": [{"port_id": "p1", "net_id": "n1", "mac_addr": "fa:16"}]},
    )
    out = await call(
        app, "list_resources", {"resource": "compute.server_interface", "parent_id": SERVER_ID}
    )
    assert not out.is_error, out.payload
    assert out.payload["data"]["items"][0]["port_id"] == "p1"


async def test_generic_filters_are_validated(fake_cloud: FakeCloud) -> None:
    app = app_for(fake_cloud)
    out = await call(
        app, "list_resources", {"resource": "compute.server", "filters": {"host": "x"}}
    )
    assert out.payload["error"]["category"] == "invalid_argument"
    assert out.payload["error"]["details"]["problems"][0]["field"] == "host"


# --------------------------------------------------------------------------- policy surface


async def test_read_only_lists_no_write_tools(fake_cloud: FakeCloud) -> None:
    app = app_for(fake_cloud)
    names = set(app.catalog.specs)
    assert {"list_servers", "list_resources", "list_operations"} <= names
    assert not names & {"delete_server", "server_action", "execute_service_operation"}
    out = await call(app, "list_operations", {"service_type": "compute"})
    ops = {o["operation"]: o for o in out.payload["data"]["operations"]}
    assert ops["compute.server.delete"]["allowed"] is False
    assert ops["compute.server.delete"]["risk"] == "high"


async def test_low_policy_offers_only_low_actions(fake_cloud: FakeCloud) -> None:
    app = app_for(fake_cloud, "low")
    assert "delete_server" not in app.catalog.specs
    out = await call(app, "server_action", {"action": "stop", "server_id": SERVER_ID})
    assert out.payload["error"]["category"] == "invalid_argument"
    assert not sent(fake_cloud, "POST")[1:]  # only the auth request


async def test_low_action_runs_without_confirmation(fake_cloud: FakeCloud) -> None:
    app = app_for(fake_cloud, "high")
    fake_cloud.mocker.post(f"{NOVA}/servers/{SERVER_ID}/action", status_code=202)
    out = await call(app, "server_action", {"action": "start", "server_id": SERVER_ID})
    assert not out.is_error, out.payload
    assert out.payload["status"] == "accepted"
    assert out.payload["data"]["final"] is False
    actions = [r for r in sent(fake_cloud, "POST") if r.url.endswith("/action")]
    assert actions[0].json() == {"os-start": None}


async def test_dry_run_sends_nothing(fake_cloud: FakeCloud) -> None:
    app = app_for(fake_cloud, "high")
    fake_cloud.mocker.post(f"{NOVA}/servers/{SERVER_ID}/action", status_code=202)
    out = await call(
        app, "server_action", {"action": "lock", "server_id": SERVER_ID, "dry_run": True}
    )
    assert out.payload["status"] == "preview"
    assert "confirmation" not in out.payload
    assert not [r for r in sent(fake_cloud, "POST") if r.url.endswith("/action")]


async def test_high_action_needs_confirmation(fake_cloud: FakeCloud) -> None:
    app = app_for(fake_cloud, "high")
    fake_cloud.mocker.post(f"{NOVA}/servers/{SERVER_ID}/action", status_code=202)
    args = {"action": "reboot", "server_id": SERVER_ID, "reboot_type": "HARD"}
    first = await call(app, "server_action", args)
    assert first.payload["status"] == "preview"
    token = first.payload["confirmation"]["token"]
    assert not [r for r in sent(fake_cloud, "POST") if r.url.endswith("/action")]

    changed = await call(
        app, "server_action", {**args, "reboot_type": "SOFT", "confirmation_token": token}
    )
    assert changed.payload["error"]["category"] == "confirmation_invalid"

    second = await call(app, "server_action", {**args, "confirmation_token": token})
    assert not second.is_error, second.payload
    actions = [r for r in sent(fake_cloud, "POST") if r.url.endswith("/action")]
    assert actions[-1].json() == {"reboot": {"type": "HARD"}}


async def test_delete_preview_lists_dependencies(fake_cloud: FakeCloud) -> None:
    app = app_for(fake_cloud, "high")
    fake_cloud.mocker.delete(f"{NOVA}/servers/{SERVER_ID}", status_code=204)
    first = await call(app, "delete_server", {"server_id": SERVER_ID})
    preview = first.payload["preview"]
    assert preview["targets"] == [{"type": "server", "id": SERVER_ID, "name": "vm-1111"}]
    deps = " ".join(preview["dependencies"])
    assert VOLUME_ID in deps
    assert "kept" in deps
    assert "10.0.0.5" in deps
    assert not sent(fake_cloud, "DELETE")

    token = first.payload["confirmation"]["token"]
    done = await call(app, "delete_server", {"server_id": SERVER_ID, "confirmation_token": token})
    assert not done.is_error, done.payload
    assert done.payload["status"] == "accepted"
    assert len(sent(fake_cloud, "DELETE")) == 1

    again = await call(app, "delete_server", {"server_id": SERVER_ID, "confirmation_token": token})
    assert again.payload["error"]["category"] == "confirmation_invalid"
    assert len(sent(fake_cloud, "DELETE")) == 1


async def test_delete_of_other_project_server_is_denied_before_preview(
    fake_cloud: FakeCloud,
) -> None:
    app = app_for(fake_cloud, "high")
    out = await call(app, "delete_server", {"server_id": OTHER_ID})
    assert out.payload["error"]["category"] == "scope_denied"
    assert "confirmation" not in out.payload


async def test_generic_execute_validates_params(fake_cloud: FakeCloud) -> None:
    app = app_for(fake_cloud, "high")
    bad = await call(
        app,
        "execute_service_operation",
        {"operation": "compute.server.start", "params": {"server_id": "../x"}},
    )
    assert bad.payload["error"]["category"] == "invalid_argument"
    fake_cloud.mocker.post(f"{NOVA}/servers/{SERVER_ID}/action", status_code=202)
    ok = await call(
        app,
        "execute_service_operation",
        {"operation": "compute.server.start", "params": {"server_id": SERVER_ID}},
    )
    assert not ok.is_error, ok.payload


async def test_keypair_import_refuses_private_key(fake_cloud: FakeCloud) -> None:
    app = app_for(fake_cloud, "low")
    out = await call(
        app,
        "execute_service_operation",
        {
            "operation": "compute.keypair.import",
            "params": {"name": "k", "public_key": "-----BEGIN OPENSSH PRIVATE KEY----- abc"},
        },
    )
    assert out.payload["error"]["category"] == "invalid_argument"
    assert "abc" not in out.text


async def test_create_server_requires_one_boot_source(fake_cloud: FakeCloud) -> None:
    app = app_for(fake_cloud, "medium")
    out = await call(app, "create_server", {"name": "x", "flavor_id": "1"})
    assert out.payload["error"]["category"] == "invalid_argument"


async def test_lock_is_final_when_observed(fake_cloud: FakeCloud) -> None:
    app = app_for(fake_cloud, "low")
    fake_cloud.mocker.post(f"{NOVA}/servers/{SERVER_ID}/action", status_code=202)
    fake_cloud.mocker.get(f"{NOVA}/servers/{SERVER_ID}", json={"server": server(locked=True)})
    out = await call(app, "server_action", {"action": "lock", "server_id": SERVER_ID})
    assert out.payload["status"] == "completed"
    assert out.payload["data"]["final"] is True


async def test_wait_polls_until_target_state(fake_cloud: FakeCloud, monkeypatch: Any) -> None:
    import openstack_mcp.services.base as base

    monkeypatch.setattr(base.time, "sleep", lambda s: None)
    app = app_for(fake_cloud, "high")
    fake_cloud.mocker.post(f"{NOVA}/servers/{SERVER_ID}/action", status_code=202)
    fake_cloud.mocker.get(
        f"{NOVA}/servers/{SERVER_ID}",
        [
            {"json": {"server": server(status="SHUTOFF")}},  # target lookup before the action
            {"json": {"server": server(status="SHUTOFF")}},
            {
                "json": {
                    "server": server(status="SHUTOFF", **{"OS-EXT-STS:task_state": "powering-on"})
                }
            },
            {"json": {"server": server(status="ACTIVE")}},
        ],
    )
    out = await call(
        app, "server_action", {"action": "start", "server_id": SERVER_ID, "wait": True}
    )
    assert not out.is_error, out.payload
    assert out.payload["status"] == "completed"
    assert out.payload["data"]["state"] == "ACTIVE"
    assert out.payload["data"]["final"] is True


async def test_usage_sends_offset_free_utc_timestamps(fake_cloud: FakeCloud) -> None:
    """Nova rejects ``+00:00`` ("Invalid datetime string"); found against a live 2026.2 cloud."""
    import re
    from urllib.parse import parse_qs, urlsplit

    app = app_for(fake_cloud)
    fake_cloud.mocker.get(
        re.compile(rf"{NOVA}/os-simple-tenant-usage/{PROJECT_A}.*"),
        json={"tenant_usage": {"tenant_id": PROJECT_A, "total_vcpus_usage": 1.5}},
    )
    out = await call(
        app,
        "get_compute_usage",
        {"start": "2026-11-01T02:00:00+02:00", "end": "2026-11-02T00:00:00Z"},
    )
    assert not out.is_error, out.payload
    query = parse_qs(urlsplit(fake_cloud.mocker.request_history[-1].url).query)
    assert query["start"] == ["2026-11-01T00:00:00"]  # converted to UTC, offset dropped
    assert query["end"] == ["2026-11-02T00:00:00"]
    default = await call(app, "get_compute_usage", {})
    assert not default.is_error, default.payload
    stamp = parse_qs(urlsplit(fake_cloud.mocker.request_history[-1].url).query)["start"][0]
    assert re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(\.\d+)?", stamp), stamp
