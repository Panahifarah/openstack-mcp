"""Nova operations: the ownership of boot sources and attachments, and the requests sent."""

from __future__ import annotations

import json
from typing import Any

import pytest

from openstack_mcp.services import base
from tests.conftest import PROJECT_A, PROJECT_B, FakeCloud
from tests.unit.test_compute_tools import NOVA, SERVER_ID, install_nova, server
from tests.unit.test_octavia_ops import run
from tests.unit.test_service_tools import CINDER, NEUTRON, app_for, call, history

pytestmark = pytest.mark.anyio

NEW = "12121212-2222-3333-4444-555555555555"
NET = "a0000000-0000-0000-0000-0000000000f1"
PORT = "b0000000-0000-0000-0000-000000000001"
VOL = "aaaaaaaa-0000-0000-0000-000000000001"
GROUP = "6a000000-0000-0000-0000-000000000001"
SG = "5e000000-0000-0000-0000-000000000001"
IMAGE = "1a000000-0000-0000-0000-000000000001"
SERVER_URL = f"{NOVA}/servers/{SERVER_ID}"


@pytest.fixture(autouse=True)
def no_sleep(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(base.time, "sleep", lambda s: None)


def app(cloud: FakeCloud, max_risk: str = "high") -> Any:
    application = app_for(cloud, max_risk)
    install_nova(cloud)
    return application


def nova_posts(cloud: FakeCloud, path: str = "/servers") -> list[Any]:
    return [r for r in history(cloud, "POST", NOVA) if r.path.endswith(path)]


def action_body(cloud: FakeCloud) -> dict[str, Any]:
    (request,) = history(cloud, "POST", f"/servers/{SERVER_ID}/action")
    body: dict[str, Any] = json.loads(request.body)
    return body


def mock_network(cloud: FakeCloud, project: str, *, shared: bool = False) -> None:
    body = {"id": NET, "name": "n", "project_id": project, "shared": shared}
    cloud.mocker.get(
        f"{NEUTRON}/networks/{NET}", json={"network": {**body, "router:external": False}}
    )


def mock_new_server(cloud: FakeCloud) -> None:
    cloud.mocker.post(f"{NOVA}/servers", status_code=202, json={"server": {"id": NEW}})
    cloud.mocker.get(f"{NOVA}/servers/{NEW}", json={"server": server(NEW, status="BUILD")})


def create(**extra: Any) -> dict[str, Any]:
    return {"name": "web", "flavor_id": "1", "image_id": IMAGE, **extra}


def volume(project: str) -> dict[str, Any]:
    body = {"id": VOL, "status": "available", "os-vol-tenant-attr:tenant_id": project}
    return {"volume": {**body, "attachments": []}}


def security_group(project: str) -> dict[str, Any]:
    return {"id": SG, "name": "web", "project_id": project}


# ------------------------------------------------------------------------------- create


async def test_create_sends_every_source(fake_cloud: FakeCloud) -> None:
    application = app(fake_cloud, "medium")
    mock_network(fake_cloud, PROJECT_A)
    fake_cloud.mocker.get(
        f"{NEUTRON}/ports/{PORT}", json={"port": {"id": PORT, "project_id": PROJECT_A}}
    )
    fake_cloud.mocker.get(
        f"{NOVA}/os-server-groups/{GROUP}",
        json={"server_group": {"id": GROUP, "name": "g", "project_id": PROJECT_A}},
    )
    fake_cloud.mocker.get(
        f"{NEUTRON}/security-groups", json={"security_groups": [security_group(PROJECT_A)]}
    )
    mock_new_server(fake_cloud)
    params = create(
        network_ids=[NET],
        port_ids=[PORT],
        key_name="k",
        security_groups=["web"],
        server_group_id=GROUP,
        metadata={"role": "web"},
        availability_zone="az1",
    )
    out = await call(application, "create_server", params)
    assert out.payload["status"] == "accepted", out.payload
    assert out.payload["data"]["state"] == "BUILD"
    (request,) = nova_posts(fake_cloud)
    sent = json.loads(request.body)
    assert sent["server"]["networks"] == [{"uuid": NET}, {"port": PORT}]
    assert sent["server"]["security_groups"] == [{"name": "web"}]
    assert sent["server"]["imageRef"] == IMAGE
    assert sent["server"]["key_name"] == "k"
    assert sent["server"]["metadata"] == {"role": "web"}
    assert sent["OS-SCH-HNT:scheduler_hints"] == {"group": GROUP}
    (lookup,) = history(fake_cloud, "GET", "/security-groups")
    assert lookup.qs == {"name": ["web"], "project_id": [PROJECT_A.lower()]}


async def test_create_from_volume_keeps_the_volume(fake_cloud: FakeCloud) -> None:
    application = app(fake_cloud, "medium")
    fake_cloud.mocker.get(f"{CINDER}/volumes/{VOL}", json=volume(PROJECT_A))
    mock_new_server(fake_cloud)
    out = await call(
        application, "create_server", {"name": "web", "flavor_id": "1", "boot_volume_id": VOL}
    )
    assert out.payload["status"] == "accepted", out.payload
    (request,) = nova_posts(fake_cloud)
    (mapping,) = json.loads(request.body)["server"]["block_device_mapping_v2"]
    assert mapping["uuid"] == VOL
    assert mapping["delete_on_termination"] is False
    assert mapping["boot_index"] == 0


async def test_create_on_a_shared_network_of_another_project(fake_cloud: FakeCloud) -> None:
    application = app(fake_cloud, "medium")
    mock_network(fake_cloud, PROJECT_B, shared=True)
    mock_new_server(fake_cloud)
    out = await call(application, "create_server", create(network_ids=[NET]))
    assert out.payload["status"] == "accepted", out.payload
    assert len(nova_posts(fake_cloud)) == 1


async def test_create_refuses_a_foreign_private_network(fake_cloud: FakeCloud) -> None:
    application = app(fake_cloud, "medium")
    mock_network(fake_cloud, PROJECT_B)
    out = await call(application, "create_server", create(network_ids=[NET]))
    assert out.payload["error"]["category"] == "scope_denied", out.payload
    assert not nova_posts(fake_cloud)


async def test_create_refuses_a_foreign_port(fake_cloud: FakeCloud) -> None:
    application = app(fake_cloud, "medium")
    fake_cloud.mocker.get(
        f"{NEUTRON}/ports/{PORT}", json={"port": {"id": PORT, "project_id": PROJECT_B}}
    )
    out = await call(application, "create_server", create(port_ids=[PORT]))
    assert out.payload["error"]["category"] == "scope_denied", out.payload
    assert not nova_posts(fake_cloud)


async def test_create_refuses_a_foreign_boot_volume(fake_cloud: FakeCloud) -> None:
    application = app(fake_cloud, "medium")
    fake_cloud.mocker.get(f"{CINDER}/volumes/{VOL}", json=volume(PROJECT_B))
    out = await call(
        application, "create_server", {"name": "web", "flavor_id": "1", "boot_volume_id": VOL}
    )
    assert out.payload["error"]["category"] == "scope_denied", out.payload
    assert not nova_posts(fake_cloud)


async def test_create_refuses_a_foreign_server_group(fake_cloud: FakeCloud) -> None:
    application = app(fake_cloud, "medium")
    fake_cloud.mocker.get(
        f"{NOVA}/os-server-groups/{GROUP}",
        json={"server_group": {"id": GROUP, "name": "g", "project_id": PROJECT_B}},
    )
    out = await call(application, "create_server", create(server_group_id=GROUP))
    assert out.payload["error"]["category"] == "scope_denied", out.payload
    assert not nova_posts(fake_cloud)


async def test_create_refuses_a_foreign_security_group_id(fake_cloud: FakeCloud) -> None:
    application = app(fake_cloud, "medium")
    fake_cloud.mocker.get(
        f"{NEUTRON}/security-groups/{SG}", json={"security_group": security_group(PROJECT_B)}
    )
    out = await call(application, "create_server", create(security_groups=[SG]))
    assert out.payload["error"]["category"] == "scope_denied", out.payload
    assert not nova_posts(fake_cloud)


@pytest.mark.parametrize(("found", "category"), [(0, "not_found"), (2, "invalid_argument")])
async def test_create_needs_one_security_group_of_that_name(
    fake_cloud: FakeCloud, found: int, category: str
) -> None:
    application = app(fake_cloud, "medium")
    groups = [security_group(PROJECT_A) for _ in range(found)]
    fake_cloud.mocker.get(f"{NEUTRON}/security-groups", json={"security_groups": groups})
    out = await call(application, "create_server", create(security_groups=["web"]))
    assert out.payload["error"]["category"] == category, out.payload
    assert not nova_posts(fake_cloud)


# ------------------------------------------------------------------------------- attachments


async def test_attach_refuses_a_foreign_volume(fake_cloud: FakeCloud) -> None:
    application = app(fake_cloud, "medium")
    fake_cloud.mocker.get(f"{CINDER}/volumes/{VOL}", json=volume(PROJECT_B))
    out = await run(
        application, "compute.server.attach_volume", {"server_id": SERVER_ID, "volume_id": VOL}
    )
    assert out.payload["error"]["category"] == "scope_denied", out.payload
    assert not nova_posts(fake_cloud, "/os-volume_attachments")


async def test_attach_sends_the_device(fake_cloud: FakeCloud) -> None:
    application = app(fake_cloud, "medium")
    fake_cloud.mocker.get(f"{CINDER}/volumes/{VOL}", json=volume(PROJECT_A))
    fake_cloud.mocker.post(
        f"{SERVER_URL}/os-volume_attachments",
        json={"volumeAttachment": {"id": VOL, "volumeId": VOL, "device": "/dev/vdb"}},
    )
    params = {"server_id": SERVER_ID, "volume_id": VOL, "device": "/dev/vdb"}
    out = await run(application, "compute.server.attach_volume", params)
    assert out.payload["status"] == "accepted", out.payload
    assert out.payload["data"]["detail"] == {"volume_id": VOL, "device": "/dev/vdb"}
    (request,) = nova_posts(fake_cloud, "/os-volume_attachments")
    assert json.loads(request.body) == {"volumeAttachment": {"volumeId": VOL, "device": "/dev/vdb"}}


async def test_detach_sends_delete(fake_cloud: FakeCloud) -> None:
    application = app(fake_cloud)
    fake_cloud.mocker.delete(f"{SERVER_URL}/os-volume_attachments/{VOL}", status_code=202)
    out = await run(
        application, "compute.server.detach_volume", {"server_id": SERVER_ID, "volume_id": VOL}
    )
    assert out.payload["status"] == "accepted", out.payload
    assert len(history(fake_cloud, "DELETE", f"/os-volume_attachments/{VOL}")) == 1


async def test_add_security_group_refuses_a_foreign_group(fake_cloud: FakeCloud) -> None:
    application = app(fake_cloud)
    fake_cloud.mocker.get(
        f"{NEUTRON}/security-groups/{SG}", json={"security_group": security_group(PROJECT_B)}
    )
    params = {"server_id": SERVER_ID, "security_group": SG}
    out = await run(application, "compute.server.add_security_group", params)
    assert out.payload["error"]["category"] == "scope_denied", out.payload
    assert not history(fake_cloud, "POST", "/action")


async def test_add_and_remove_security_group(fake_cloud: FakeCloud) -> None:
    application = app(fake_cloud)
    fake_cloud.mocker.get(
        f"{NEUTRON}/security-groups", json={"security_groups": [security_group(PROJECT_A)]}
    )
    fake_cloud.mocker.post(f"{SERVER_URL}/action", status_code=202)
    params = {"server_id": SERVER_ID, "security_group": "web"}
    out = await run(application, "compute.server.add_security_group", params)
    assert out.payload["status"] == "completed", out.payload
    out = await run(application, "compute.server.remove_security_group", params)
    assert out.payload["status"] == "completed", out.payload
    bodies = [json.loads(r.body) for r in history(fake_cloud, "POST", "/action")]
    assert bodies == [
        {"addSecurityGroup": {"name": "web"}},
        {"removeSecurityGroup": {"name": "web"}},
    ]


# ------------------------------------------------------------------------------- lifecycle


async def test_delete_waits_until_gone(fake_cloud: FakeCloud) -> None:
    application = app(fake_cloud)

    def lookup(request: Any, context: Any) -> dict[str, Any]:
        if history(fake_cloud, "DELETE", SERVER_URL):
            context.status_code = 404
            return {}
        return {"server": server()}

    fake_cloud.mocker.get(SERVER_URL, json=lookup)
    fake_cloud.mocker.delete(SERVER_URL, status_code=204)
    out = await run_tool(application, "delete_server", {"server_id": SERVER_ID, "wait": True})
    assert out.payload["status"] == "completed", out.payload
    assert out.payload["data"]["state"] == "DELETED"
    assert out.payload["data"]["final"] is True


async def test_resize_preview_names_the_flavor_and_sends_it(fake_cloud: FakeCloud) -> None:
    application = app(fake_cloud)
    flavor = {"id": "2", "name": "m1.large", "vcpus": 4, "ram": 8192, "disk": 80}
    fake_cloud.mocker.get(f"{NOVA}/flavors/2", json={"flavor": flavor})
    fake_cloud.mocker.post(f"{SERVER_URL}/action", status_code=202)
    args = {"server_id": SERVER_ID, "flavor_id": "2"}
    preview = await call(application, "resize_server", args)
    assert (
        "target flavor m1.large: 4 vCPU, 8192 MiB, 80 GiB"
        in (preview.payload["preview"]["dependencies"])
    ), preview.payload
    out = await run_tool(application, "resize_server", args)
    assert out.payload["status"] == "accepted", out.payload
    assert "confirm_resize" in out.payload["data"]["detail"]["next_step"]
    assert action_body(fake_cloud) == {"resize": {"flavorRef": "2"}}


async def run_tool(application: Any, tool: str, args: dict[str, Any]) -> Any:
    out = await call(application, tool, args)
    if out.payload.get("status") != "preview":
        return out
    token = out.payload["confirmation"]["token"]
    return await call(application, tool, {**args, "confirmation_token": token})


@pytest.mark.parametrize(
    ("operation", "params", "body"),
    [
        ("compute.server.rebuild", {"image_id": IMAGE}, {"rebuild": {"imageRef": IMAGE}}),
        ("compute.server.rescue", {"image_id": IMAGE}, {"rescue": {"rescue_image_ref": IMAGE}}),
        ("compute.server.migrate", {}, {"migrate": None}),
        (
            "compute.server.migrate",
            {"live": True},
            {"os-migrateLive": {"host": None, "block_migration": "auto"}},
        ),
    ],
)
async def test_actions_send_their_body(
    fake_cloud: FakeCloud, operation: str, params: dict[str, Any], body: dict[str, Any]
) -> None:
    application = app(fake_cloud)
    fake_cloud.mocker.post(f"{SERVER_URL}/action", status_code=202, json={})
    out = await run(application, operation, {"server_id": SERVER_ID, **params})
    assert out.payload["status"] in {"accepted", "completed"}, out.payload
    assert action_body(fake_cloud) == body


async def test_action_error_state_is_a_conflict(fake_cloud: FakeCloud) -> None:
    application = app(fake_cloud)
    fake_cloud.mocker.post(f"{SERVER_URL}/action", status_code=202)
    failed = server(status="ERROR", fault={"message": "No valid host was found."})
    fake_cloud.mocker.get(
        SERVER_URL,
        [{"json": {"server": server()}}] * 3 + [{"json": {"server": failed}}],
    )
    params = {"server_id": SERVER_ID, "image_id": IMAGE, "wait": True}
    out = await run(application, "compute.server.rebuild", params)
    assert out.payload["error"]["category"] == "conflict", out.payload
    assert "No valid host was found." in out.payload["error"]["message"]


async def test_snapshot_is_accepted(fake_cloud: FakeCloud) -> None:
    application = app(fake_cloud, "medium")
    fake_cloud.mocker.post(f"{SERVER_URL}/action", status_code=202, json={"image_id": IMAGE})
    fake_cloud.mocker.get(
        f"https://glance.example.com/v2/images/{IMAGE}",
        json={"id": IMAGE, "name": "snap", "status": "queued"},
    )
    out = await run(
        application, "compute.server.create_image", {"server_id": SERVER_ID, "name": "snap"}
    )
    assert out.payload["status"] == "accepted", out.payload
    assert out.payload["data"]["resource_id"] == IMAGE
    assert action_body(fake_cloud) == {"createImage": {"name": "snap"}}


async def test_metadata_set_and_delete(fake_cloud: FakeCloud) -> None:
    application = app(fake_cloud, "low")
    fake_cloud.mocker.post(f"{SERVER_URL}/metadata", json={"metadata": {"role": "web"}})
    fake_cloud.mocker.delete(f"{SERVER_URL}/metadata/role", status_code=204)
    params = {"server_id": SERVER_ID, "metadata": {"role": "web"}}
    out = await run(application, "compute.server.set_metadata", params)
    assert out.payload["status"] == "completed", out.payload
    (request,) = history(fake_cloud, "POST", "/metadata")
    assert json.loads(request.body) == {"metadata": {"role": "web"}}
    params = {"server_id": SERVER_ID, "keys": ["role"]}
    out = await run(application, "compute.server.delete_metadata", params)
    assert out.payload["data"]["detail"] == {"removed_keys": ["role"]}, out.payload
    assert len(history(fake_cloud, "DELETE", "/metadata/role")) == 1


async def test_console_url_of_a_foreign_server_is_refused(fake_cloud: FakeCloud) -> None:
    application = app(fake_cloud, "medium")
    other = "99999999-2222-3333-4444-555555555555"
    out = await run(application, "compute.server.get_console_url", {"server_id": other})
    assert out.payload["error"]["category"] == "scope_denied", out.payload
    assert not history(fake_cloud, "POST", "/action")


async def test_console_url_is_returned(fake_cloud: FakeCloud) -> None:
    application = app(fake_cloud, "medium")
    console = {"console": {"type": "novnc", "url": "https://c/x"}}
    fake_cloud.mocker.post(f"{SERVER_URL}/action", json=console)
    out = await run(application, "compute.server.get_console_url", {"server_id": SERVER_ID})
    assert out.payload["data"]["detail"] == {"type": "novnc", "url": "https://c/x"}, out.payload
    assert action_body(fake_cloud) == {"os-getVNCConsole": {"type": "novnc"}}


# ------------------------------------------------------------------------------- key pairs, groups


async def test_keypair_delete_preview_and_delete(fake_cloud: FakeCloud) -> None:
    application = app(fake_cloud)
    fake_cloud.mocker.get(
        f"{NOVA}/os-keypairs/k", json={"keypair": {"name": "k", "fingerprint": "f"}}
    )
    fake_cloud.mocker.delete(f"{NOVA}/os-keypairs/k", status_code=202)
    out = await run(application, "compute.keypair.delete", {"name": "k"})
    assert out.payload["status"] == "completed", out.payload
    assert len(history(fake_cloud, "DELETE", "/os-keypairs/k")) == 1


async def test_server_group_create_and_foreign_delete(fake_cloud: FakeCloud) -> None:
    application = app(fake_cloud)
    group = {"id": GROUP, "name": "g", "policy": "anti-affinity", "project_id": PROJECT_A}
    fake_cloud.mocker.post(f"{NOVA}/os-server-groups", json={"server_group": group})
    out = await run(
        application, "compute.server_group.create", {"name": "g", "policy": "anti-affinity"}
    )
    assert out.payload["data"]["resource_id"] == GROUP, out.payload
    (request,) = history(fake_cloud, "POST", "/os-server-groups")
    assert json.loads(request.body)["server_group"]["policy"] == "anti-affinity"
    fake_cloud.mocker.get(
        f"{NOVA}/os-server-groups/{GROUP}",
        json={"server_group": {**group, "project_id": PROJECT_B}},
    )
    out = await run(application, "compute.server_group.delete", {"server_group_id": GROUP})
    assert out.payload["error"]["category"] == "scope_denied", out.payload
    assert not history(fake_cloud, "DELETE", "/os-server-groups")
