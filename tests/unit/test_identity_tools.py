"""Keystone tools against fake Keystone responses."""

from __future__ import annotations

from typing import Any

import pytest

from openstack_mcp.app import Application, build_application
from tests.conftest import AUTH_URL, PROJECT_A, PROJECT_B, USER_ID, FakeCloud, make_settings

pytestmark = pytest.mark.anyio

ROLE_ID = "r" * 32
OTHER_USER = "o" * 32


def app_for(cloud: FakeCloud, max_risk: str = "read", **profile: Any) -> Application:
    policy = {"read_only": max_risk == "read", "max_risk": max_risk}
    settings = make_settings(clouds=[{"name": "test", "policy": policy, **profile}])
    for pid, name in ((PROJECT_A, "demo"), (PROJECT_B, "other")):
        cloud.mocker.get(
            f"{AUTH_URL}/projects/{pid}",
            json={"project": {"id": pid, "name": name, "domain_id": "default"}},
        )
    cloud.mocker.get(
        f"{AUTH_URL}/roles/{ROLE_ID}", json={"role": {"id": ROLE_ID, "name": "member"}}
    )
    return build_application(settings, connection_factory=cloud.connection_factory)


async def call(app: Application, tool: str, args: dict[str, Any]) -> Any:
    return await app.executor.call(app.catalog.specs[tool], args)


async def test_list_users_never_returns_passwords(fake_cloud: FakeCloud) -> None:
    app = app_for(fake_cloud)
    fake_cloud.mocker.get(
        f"{AUTH_URL}/users",
        json={
            "users": [
                {"id": OTHER_USER, "name": "bob", "password": "hunter2", "domain_id": "default"}
            ],
            "links": {"next": None},
        },
    )
    out = await call(app, "list_users", {})
    assert not out.is_error, out.payload
    assert out.payload["data"]["items"][0]["name"] == "bob"
    assert "hunter2" not in out.text


async def test_grant_outside_project_allowlist_is_denied(fake_cloud: FakeCloud) -> None:
    app = app_for(fake_cloud, "high", projects=[PROJECT_A])
    out = await call(
        app,
        "grant_project_role",
        {"project_id": PROJECT_B, "role_id": ROLE_ID, "user_id": OTHER_USER},
    )
    assert out.payload["error"]["category"] == "scope_denied"
    assert not [r for r in fake_cloud.mocker.request_history if r.method == "PUT"]


async def test_grant_previews_then_executes(fake_cloud: FakeCloud) -> None:
    app = app_for(fake_cloud, "high", projects=[PROJECT_A])
    put_url = f"{AUTH_URL}/projects/{PROJECT_A}/users/{OTHER_USER}/roles/{ROLE_ID}"
    fake_cloud.mocker.put(put_url, status_code=204)
    args = {"project_id": PROJECT_A, "role_id": ROLE_ID, "user_id": OTHER_USER}
    first = await call(app, "grant_project_role", args)
    assert first.payload["status"] == "preview"
    assert "member" in first.payload["preview"]["targets"][0]["name"]
    token = first.payload["confirmation"]["token"]
    done = await call(app, "grant_project_role", {**args, "confirmation_token": token})
    assert not done.is_error, done.payload
    assert [r.url for r in fake_cloud.mocker.request_history if r.method == "PUT"] == [put_url]


async def test_grant_needs_exactly_one_actor(fake_cloud: FakeCloud) -> None:
    app = app_for(fake_cloud, "high")
    out = await call(app, "grant_project_role", {"project_id": PROJECT_A, "role_id": ROLE_ID})
    assert out.payload["error"]["category"] == "invalid_argument"


async def test_refuses_to_delete_own_user(fake_cloud: FakeCloud) -> None:
    app = app_for(fake_cloud, "high")
    fake_cloud.mocker.get(
        f"{AUTH_URL}/users/{USER_ID}", json={"user": {"id": USER_ID, "name": "tester"}}
    )
    fake_cloud.mocker.get(f"{AUTH_URL}/role_assignments", json={"role_assignments": []})
    args = {"operation": "identity.user.delete", "params": {"user_id": USER_ID}}
    first = await call(app, "execute_service_operation", args)
    assert "server itself authenticates" in " ".join(first.payload["preview"]["dependencies"])
    token = first.payload["confirmation"]["token"]
    done = await call(app, "execute_service_operation", {**args, "confirmation_token": token})
    assert done.payload["error"]["category"] == "conflict"
    assert not [r for r in fake_cloud.mocker.request_history if r.method == "DELETE"]


async def test_create_user_has_no_password_parameter(fake_cloud: FakeCloud) -> None:
    app = app_for(fake_cloud, "medium")
    out = await call(
        app,
        "execute_service_operation",
        {"operation": "identity.user.create", "params": {"name": "x", "password": "p"}},
    )
    assert out.payload["error"]["category"] == "invalid_argument"
    assert "password" in str(out.payload["error"]["details"])


def test_preview_warns_when_deleting_own_application_credential() -> None:
    from types import SimpleNamespace

    from keystoneauth1.identity.v3 import ApplicationCredential

    from openstack_mcp.services import identity

    auth = ApplicationCredential(
        auth_url=AUTH_URL, application_credential_id="mine", application_credential_secret="s"
    )
    ctx: Any = SimpleNamespace(conn=SimpleNamespace(session=SimpleNamespace(auth=auth)))
    own = identity._appcred_deps(ctx, identity.AppCredRef(application_credential_id="mine"))
    other = identity._appcred_deps(ctx, identity.AppCredRef(application_credential_id="other"))
    assert own
    assert "server itself uses" in own[0]
    assert other == []
