"""Glance operations: ownership of the target, delete preview, updates and URL import."""

from __future__ import annotations

import json
from typing import Any

import pytest

from tests.conftest import PROJECT_A, PROJECT_B, FakeCloud
from tests.unit.test_compute_tools import install_nova
from tests.unit.test_octavia_ops import run
from tests.unit.test_service_tools import (
    GLANCE,
    IMG_FOREIGN,
    IMG_OWN,
    IMG_PUBLIC,
    NOVA,
    app_for,
    call,
    history,
    image,
    paged,
)

pytestmark = pytest.mark.anyio

OWN_URL = f"{GLANCE}/images/{IMG_OWN}"
URL = "https://images.example.org/x.qcow2"


def own(**extra: Any) -> dict[str, Any]:
    return {**image(IMG_OWN, "private", PROJECT_A), **extra}


def with_servers(cloud: FakeCloud, count: int) -> None:
    install_nova(cloud)
    servers = [{"id": f"s{i}", "name": f"s{i}"} for i in range(count)]
    cloud.mocker.get(f"{NOVA}/servers/detail", json=paged("servers", servers))


async def test_private_filter_is_pinned_to_the_project(fake_cloud: FakeCloud) -> None:
    app = app_for(fake_cloud)
    fake_cloud.mocker.get(f"{GLANCE}/images", json=paged("images", [own()]))
    out = await call(app, "list_images", {"visibility": "private"})
    assert not out.is_error, out.payload
    query = history(fake_cloud, "GET", "/images")[0].qs
    assert query["owner"] == [PROJECT_A]
    assert query["visibility"] == ["private"]


async def test_delete_preview_lists_protection_and_servers(fake_cloud: FakeCloud) -> None:
    app = app_for(fake_cloud, "high")
    fake_cloud.mocker.get(OWN_URL, json=own(is_protected=True, protected=True))
    with_servers(fake_cloud, 2)
    args = {"operation": "image.image.delete", "params": {"image_id": IMG_OWN}}
    out = await call(app, "execute_service_operation", args)
    assert out.payload["status"] == "preview", out.payload
    deps = out.payload["preview"]["dependencies"]
    assert "visibility private, status active" in deps
    assert any("protected" in d for d in deps)
    assert "2 server(s) of this project were booted from it" in deps
    servers = history(fake_cloud, "GET", "/servers/detail")[0].qs
    assert servers["image"] == [IMG_OWN]
    assert not history(fake_cloud, "DELETE")


async def test_delete_runs_after_confirmation(fake_cloud: FakeCloud) -> None:
    app = app_for(fake_cloud, "high")
    fake_cloud.mocker.get(OWN_URL, json=own())
    with_servers(fake_cloud, 0)
    fake_cloud.mocker.delete(OWN_URL, status_code=204)
    out = await run(app, "image.image.delete", {"image_id": IMG_OWN})
    assert not out.is_error, out.payload
    assert out.payload["data"]["resource_id"] == IMG_OWN
    assert len(history(fake_cloud, "DELETE", IMG_OWN)) == 1


async def test_public_image_of_another_project_cannot_be_changed(fake_cloud: FakeCloud) -> None:
    app = app_for(fake_cloud, "high")
    foreign = image(IMG_PUBLIC, "public", PROJECT_B)
    fake_cloud.mocker.get(f"{GLANCE}/images/{IMG_PUBLIC}", json=foreign)
    for operation, extra in (
        ("image.image.delete", {}),
        ("image.image.update", {"name": "mine"}),
        ("image.image.set_visibility", {"visibility": "private"}),
        ("image.image.deactivate", {}),
    ):
        params = {"image_id": IMG_PUBLIC, **extra}
        out = await call(
            app, "execute_service_operation", {"operation": operation, "params": params}
        )
        assert out.payload["error"]["category"] == "scope_denied", (operation, out.payload)
    assert not history(fake_cloud, "DELETE")
    assert not history(fake_cloud, "PATCH")
    assert not history(fake_cloud, "POST", GLANCE)


async def test_update_sends_only_the_given_fields(fake_cloud: FakeCloud) -> None:
    app = app_for(fake_cloud, "low")
    fake_cloud.mocker.get(OWN_URL, json=own())
    fake_cloud.mocker.patch(OWN_URL, json=own(name="renamed", min_ram=512))
    params = {"image_id": IMG_OWN, "name": "renamed", "min_ram": 512}
    out = await run(app, "image.image.update", params)
    assert not out.is_error, out.payload
    assert out.payload["data"]["resource_name"] == "renamed"
    patch = json.loads(history(fake_cloud, "PATCH")[0].text)
    paths = {op["path"]: op["value"] for op in patch}
    assert paths == {"/name": "renamed", "/min_ram": 512}


async def test_update_without_fields_is_refused(fake_cloud: FakeCloud) -> None:
    app = app_for(fake_cloud, "low")
    fake_cloud.mocker.get(OWN_URL, json=own())
    out = await run(app, "image.image.update", {"image_id": IMG_OWN})
    assert out.payload["error"]["category"] == "invalid_argument", out.payload
    assert not history(fake_cloud, "PATCH")


async def test_set_visibility_and_protection(fake_cloud: FakeCloud) -> None:
    app = app_for(fake_cloud, "high")
    fake_cloud.mocker.get(OWN_URL, json=own())
    with_servers(fake_cloud, 0)
    fake_cloud.mocker.patch(
        OWN_URL,
        [{"json": own(visibility="shared")}, {"json": own(protected=True)}],
    )
    out = await run(
        app, "image.image.set_visibility", {"image_id": IMG_OWN, "visibility": "shared"}
    )
    assert not out.is_error, out.payload
    assert out.payload["data"]["detail"]["visibility"] == "shared"
    out = await run(app, "image.image.set_protected", {"image_id": IMG_OWN, "protected": True})
    assert not out.is_error, out.payload
    assert out.payload["data"]["detail"]["protected"] is True
    first, second = (json.loads(r.text) for r in history(fake_cloud, "PATCH"))
    assert {op["path"]: op["value"] for op in first} == {"/visibility": "shared"}
    assert {op["path"]: op["value"] for op in second} == {"/protected": True}


async def test_deactivate_and_reactivate(fake_cloud: FakeCloud) -> None:
    app = app_for(fake_cloud, "high")
    fake_cloud.mocker.get(OWN_URL, json=own())
    with_servers(fake_cloud, 0)
    for action in ("deactivate", "reactivate"):
        fake_cloud.mocker.post(f"{OWN_URL}/actions/{action}", status_code=204)
        out = await run(app, f"image.image.{action}", {"image_id": IMG_OWN})
        assert not out.is_error, (action, out.payload)
        assert len(history(fake_cloud, "POST", f"/actions/{action}")) == 1


def importing(cloud: FakeCloud, methods: list[str], **import_reply: Any) -> Any:
    """Allow URL import; Glance offers ``methods`` and answers with ``import_reply``."""
    info = {"import-methods": {"type": "array", "value": methods}}
    cloud.mocker.get(f"{GLANCE}/info/import", json=info)
    created = {**own(status="queued", name="x"), "id": IMG_OWN}
    cloud.mocker.post(f"{GLANCE}/images", status_code=201, json=created)
    cloud.mocker.post(f"{OWN_URL}/import", **(import_reply or {"status_code": 202}))
    cloud.mocker.get(OWN_URL, json=created)
    return app_for(cloud, "medium", policy={"allow_url_import": True})


IMPORT = {"name": "x", "url": URL}


async def test_url_import_when_allowed_is_accepted_not_final(fake_cloud: FakeCloud) -> None:
    app = importing(fake_cloud, ["glance-direct", "web-download"])
    params = {**IMPORT, "min_disk": 10}
    out = await run(app, "image.image.import_from_url", params)
    assert not out.is_error, out.payload
    assert out.payload["status"] == "accepted"
    data = out.payload["data"]
    assert (data["final"], data["resource_id"], data["state"]) == (False, IMG_OWN, "queued")
    body = json.loads(history(fake_cloud, "POST", "/import")[0].text)
    assert body["method"] == {"name": "web-download", "uri": URL}
    create = json.loads(history(fake_cloud, "POST", f"{GLANCE}/images")[0].text)
    assert create == {
        "name": "x",
        "disk_format": "qcow2",
        "container_format": "bare",
        "min_disk": 10,
    }
    assert not history(fake_cloud, "DELETE")


async def test_url_import_without_web_download_creates_nothing(fake_cloud: FakeCloud) -> None:
    app = importing(fake_cloud, ["glance-direct"])
    out = await run(app, "image.image.import_from_url", IMPORT)
    error = out.payload["error"]
    assert error["category"] == "unsupported", out.payload
    assert error["details"]["import_methods"] == ["glance-direct"]
    assert not history(fake_cloud, "POST", GLANCE)


async def test_rejected_import_removes_the_queued_image(fake_cloud: FakeCloud) -> None:
    reply = {"status_code": 409, "json": {"message": "busy"}}
    app = importing(fake_cloud, ["web-download"], **reply)
    fake_cloud.mocker.delete(OWN_URL, status_code=204)
    out = await run(app, "image.image.import_from_url", IMPORT)
    assert out.payload["error"]["category"] == "conflict", out.payload
    assert len(history(fake_cloud, "DELETE", IMG_OWN)) == 1


async def test_failed_cleanup_names_the_leftover_image(fake_cloud: FakeCloud) -> None:
    reply = {"status_code": 409, "json": {"message": "busy"}}
    app = importing(fake_cloud, ["web-download"], **reply)
    fake_cloud.mocker.delete(OWN_URL, status_code=403)
    out = await run(app, "image.image.import_from_url", IMPORT)
    error = out.payload["error"]
    assert error["category"] == "conflict", out.payload
    assert error["details"]["image_id"] == IMG_OWN
    assert f"The queued image {IMG_OWN}" in error["message"]


@pytest.mark.parametrize(
    "url",
    [
        "https://user:pw@images.example.org/x.qcow2",
        "https:///x.qcow2",
        "ftp://images.example.org/x.qcow2",
    ],
)
async def test_url_import_rejects_unsafe_urls(fake_cloud: FakeCloud, url: str) -> None:
    app = app_for(fake_cloud, "medium", policy={"allow_url_import": True})
    args = {"operation": "image.image.import_from_url", "params": {"name": "x", "url": url}}
    out = await call(app, "execute_service_operation", args)
    assert out.payload["error"]["category"] == "invalid_argument", out.payload
    assert not history(fake_cloud, "POST", GLANCE)


async def test_foreign_private_image_is_not_a_target(fake_cloud: FakeCloud) -> None:
    app = app_for(fake_cloud, "low")
    foreign = image(IMG_FOREIGN, "private", PROJECT_B)
    fake_cloud.mocker.get(f"{GLANCE}/images/{IMG_FOREIGN}", json=foreign)
    out = await run(app, "image.image.set_protected", {"image_id": IMG_FOREIGN, "protected": False})
    assert out.payload["error"]["category"] == "scope_denied", out.payload
    assert not history(fake_cloud, "PATCH")
