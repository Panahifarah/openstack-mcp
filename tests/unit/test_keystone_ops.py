"""Keystone operations: self-protection, project previews, groups, role grants."""

from __future__ import annotations

import json
from typing import Any

import pytest

from tests.conftest import AUTH_URL, PROJECT_A, PROJECT_B, USER_ID, FakeCloud
from tests.unit.test_identity_tools import OTHER_USER, ROLE_ID, app_for
from tests.unit.test_octavia_ops import run

pytestmark = pytest.mark.anyio

GROUP = "g" * 32
CHILD = "c" * 32
UPPER_SELF = USER_ID.upper()


def history(cloud: FakeCloud, method: str, contains: str = "") -> list[Any]:
    return [r for r in cloud.mocker.request_history if r.method == method and contains in r.url]


def users(cloud: FakeCloud) -> None:
    """The server's own user, also reachable through an upper-case ID, and another user."""
    me = {"user": {"id": USER_ID, "name": "tester", "domain_id": "default"}}
    cloud.mocker.get(f"{AUTH_URL}/users/{USER_ID}", json=me)
    cloud.mocker.get(f"{AUTH_URL}/users/{UPPER_SELF}", json=me)
    other = {"user": {"id": OTHER_USER, "name": "bob", "domain_id": "default"}}
    cloud.mocker.get(f"{AUTH_URL}/users/{OTHER_USER}", json=other)
    cloud.mocker.get(f"{AUTH_URL}/role_assignments", json={"role_assignments": []})


def project_deps(cloud: FakeCloud, children: int, assignments: int) -> None:
    kids = [{"id": f"{CHILD[:-2]}{i:02d}", "name": f"c{i}"} for i in range(children)]
    cloud.mocker.get(f"{AUTH_URL}/projects?parent_id={PROJECT_A}", json={"projects": kids})
    rows = [{"role": {"id": ROLE_ID}, "user": {"id": OTHER_USER}} for _ in range(assignments)]
    cloud.mocker.get(f"{AUTH_URL}/role_assignments", json={"role_assignments": rows})


# --------------------------------------------------------------------------- self-protection


@pytest.mark.parametrize("operation", ["identity.user.delete", "identity.user.disable"])
async def test_own_user_is_recognised_by_resolved_id(fake_cloud: FakeCloud, operation: str) -> None:
    app = app_for(fake_cloud, "high")
    users(fake_cloud)
    out = await run(app, operation, {"user_id": UPPER_SELF})
    assert out.payload["error"]["category"] == "conflict", out.payload
    assert not history(fake_cloud, "DELETE")
    assert not history(fake_cloud, "PATCH")


async def test_own_user_preview_warns_by_resolved_id(fake_cloud: FakeCloud) -> None:
    app = app_for(fake_cloud, "high")
    users(fake_cloud)
    args = {"operation": "identity.user.delete", "params": {"user_id": UPPER_SELF}}
    out = await app.executor.call(app.catalog.specs["execute_service_operation"], args)
    deps = out.payload["preview"]["dependencies"]
    assert "this is the user the server itself authenticates as" in deps


async def test_other_user_is_disabled_and_deleted(fake_cloud: FakeCloud) -> None:
    app = app_for(fake_cloud, "high")
    users(fake_cloud)
    url = f"{AUTH_URL}/users/{OTHER_USER}"
    fake_cloud.mocker.patch(url, json={"user": {"id": OTHER_USER, "name": "bob", "enabled": False}})
    fake_cloud.mocker.delete(url, status_code=204)
    out = await run(app, "identity.user.disable", {"user_id": OTHER_USER})
    assert not out.is_error, out.payload
    assert json.loads(history(fake_cloud, "PATCH")[0].text) == {"user": {"enabled": False}}
    out = await run(app, "identity.user.delete", {"user_id": OTHER_USER})
    assert not out.is_error, out.payload
    assert len(history(fake_cloud, "DELETE", OTHER_USER)) == 1


async def test_own_user_can_be_enabled(fake_cloud: FakeCloud) -> None:
    app = app_for(fake_cloud, "medium")
    users(fake_cloud)
    fake_cloud.mocker.patch(f"{AUTH_URL}/users/{USER_ID}", json={"user": {"id": USER_ID}})
    out = await run(app, "identity.user.enable", {"user_id": USER_ID})
    assert not out.is_error, out.payload
    assert json.loads(history(fake_cloud, "PATCH")[0].text) == {"user": {"enabled": True}}


# --------------------------------------------------------------------------- users


async def test_user_create_and_update(fake_cloud: FakeCloud) -> None:
    app = app_for(fake_cloud, "medium")
    users(fake_cloud)
    created = {"user": {"id": OTHER_USER, "name": "carol", "domain_id": "default"}}
    fake_cloud.mocker.post(f"{AUTH_URL}/users", status_code=201, json=created)
    out = await run(app, "identity.user.create", {"name": "carol", "enabled": False})
    assert not out.is_error, out.payload
    assert "without a password" in out.payload["data"]["detail"]["note"]
    body = json.loads(history(fake_cloud, "POST", "/users")[0].text)["user"]
    assert body == {"name": "carol", "domain_id": "default", "enabled": False}

    url = f"{AUTH_URL}/users/{OTHER_USER}"
    fake_cloud.mocker.patch(url, json={"user": {"id": OTHER_USER, "email": "c@example.org"}})
    out = await run(app, "identity.user.update", {"user_id": OTHER_USER})
    assert out.payload["error"]["category"] == "invalid_argument", out.payload
    out = await run(app, "identity.user.update", {"user_id": OTHER_USER, "email": "c@example.org"})
    assert not out.is_error, out.payload
    assert json.loads(history(fake_cloud, "PATCH")[0].text) == {"user": {"email": "c@example.org"}}


# --------------------------------------------------------------------------- projects


async def test_project_delete_preview(fake_cloud: FakeCloud) -> None:
    app = app_for(fake_cloud, "high")
    project_deps(fake_cloud, children=2, assignments=3)
    args = {"operation": "identity.project.delete", "params": {"project_id": PROJECT_A}}
    out = await app.executor.call(app.catalog.specs["execute_service_operation"], args)
    deps = out.payload["preview"]["dependencies"]
    assert deps[:3] == [
        "this is the project the server itself is scoped to",
        "2 child project(s)",
        "3 role assignment(s) on the project",
    ]
    assert "orphaned" in deps[3]
    assignments = history(fake_cloud, "GET", "/role_assignments")[0].qs
    assert assignments["scope.project.id"] == [PROJECT_A]


async def test_project_preview_counts_are_bounded(fake_cloud: FakeCloud) -> None:
    app = app_for(fake_cloud, "high")
    project_deps(fake_cloud, children=0, assignments=60)
    args = {"operation": "identity.project.disable", "params": {"project_id": PROJECT_A}}
    out = await app.executor.call(app.catalog.specs["execute_service_operation"], args)
    deps = out.payload["preview"]["dependencies"]
    assert "50+ role assignment(s) on the project" in deps
    assert not any("child" in d for d in deps)


async def test_project_delete_and_allowlist(fake_cloud: FakeCloud) -> None:
    app = app_for(fake_cloud, "high", projects=[PROJECT_A])
    project_deps(fake_cloud, children=0, assignments=0)
    fake_cloud.mocker.delete(f"{AUTH_URL}/projects/{PROJECT_A}", status_code=204)
    out = await run(app, "identity.project.delete", {"project_id": PROJECT_B})
    assert out.payload["error"]["category"] == "scope_denied", out.payload
    out = await run(app, "identity.project.delete", {"project_id": PROJECT_A})
    assert not out.is_error, out.payload
    assert [r.url for r in history(fake_cloud, "DELETE")] == [f"{AUTH_URL}/projects/{PROJECT_A}"]


async def test_project_create_update_enable(fake_cloud: FakeCloud) -> None:
    app = app_for(fake_cloud, "medium")
    made = {"project": {"id": PROJECT_B, "name": "new", "domain_id": "default"}}
    fake_cloud.mocker.post(f"{AUTH_URL}/projects", status_code=201, json=made)
    out = await run(app, "identity.project.create", {"name": "new"})
    assert not out.is_error, out.payload
    assert out.payload["data"]["resource_id"] == PROJECT_B
    body = json.loads(history(fake_cloud, "POST", "/projects")[0].text)["project"]
    assert body == {"name": "new", "domain_id": "default"}

    url = f"{AUTH_URL}/projects/{PROJECT_B}"
    fake_cloud.mocker.patch(url, json=made)
    out = await run(app, "identity.project.update", {"project_id": PROJECT_B})
    assert out.payload["error"]["category"] == "invalid_argument", out.payload
    params = {"project_id": PROJECT_B, "tags": ["a"]}
    out = await run(app, "identity.project.update", params)
    assert not out.is_error, out.payload
    out = await run(app, "identity.project.enable", {"project_id": PROJECT_B})
    assert not out.is_error, out.payload
    patches = [json.loads(r.text)["project"] for r in history(fake_cloud, "PATCH")]
    assert patches == [{"tags": ["a"]}, {"enabled": True}]


# --------------------------------------------------------------------------- groups and roles


def group(cloud: FakeCloud) -> str:
    body = {"group": {"id": GROUP, "name": "ops", "domain_id": "default"}}
    cloud.mocker.get(f"{AUTH_URL}/groups/{GROUP}", json=body)
    return f"{AUTH_URL}/groups/{GROUP}/users/{OTHER_USER}"


async def test_group_membership(fake_cloud: FakeCloud) -> None:
    app = app_for(fake_cloud, "high")
    users(fake_cloud)
    url = group(fake_cloud)
    fake_cloud.mocker.put(url, status_code=204)
    fake_cloud.mocker.delete(url, status_code=204)
    params = {"group_id": GROUP, "user_id": OTHER_USER}
    preview = await app.executor.call(
        app.catalog.specs["execute_service_operation"],
        {"operation": "identity.group.add_user", "params": params},
    )
    assert preview.payload["preview"]["targets"][0]["name"] == "bob in ops"
    for operation, method in (("add_user", "PUT"), ("remove_user", "DELETE")):
        out = await run(app, f"identity.group.{operation}", params)
        assert not out.is_error, (operation, out.payload)
        assert [r.url for r in history(fake_cloud, method)] == [url]


async def test_group_create_and_delete(fake_cloud: FakeCloud) -> None:
    app = app_for(fake_cloud, "high")
    group(fake_cloud)
    made = {"group": {"id": GROUP, "name": "ops", "domain_id": "default"}}
    fake_cloud.mocker.post(f"{AUTH_URL}/groups", status_code=201, json=made)
    fake_cloud.mocker.delete(f"{AUTH_URL}/groups/{GROUP}", status_code=204)
    out = await run(app, "identity.group.create", {"name": "ops"})
    assert not out.is_error, out.payload
    out = await run(app, "identity.group.delete", {"group_id": GROUP})
    assert not out.is_error, out.payload
    assert len(history(fake_cloud, "DELETE", GROUP)) == 1


async def test_role_grant_and_revoke_for_a_group(fake_cloud: FakeCloud) -> None:
    app = app_for(fake_cloud, "high")
    url = f"{AUTH_URL}/projects/{PROJECT_A}/groups/{GROUP}/roles/{ROLE_ID}"
    fake_cloud.mocker.put(url, status_code=204)
    fake_cloud.mocker.delete(url, status_code=204)
    params = {"project_id": PROJECT_A, "role_id": ROLE_ID, "group_id": GROUP}
    out = await run(app, "identity.role.grant", params)
    assert not out.is_error, out.payload
    assert out.payload["data"]["detail"]["group_id"] == GROUP
    out = await run(app, "identity.role.revoke", params)
    assert not out.is_error, out.payload
    assert [r.url for r in history(fake_cloud, "PUT")] == [url]
    assert [r.url for r in history(fake_cloud, "DELETE")] == [url]


async def test_inherited_role_uses_the_inherit_path(fake_cloud: FakeCloud) -> None:
    app = app_for(fake_cloud, "high")
    url = (
        f"{AUTH_URL}/OS-INHERIT/projects/{PROJECT_A}/users/{OTHER_USER}"
        f"/roles/{ROLE_ID}/inherited_to_projects"
    )
    fake_cloud.mocker.put(url, status_code=204)
    params = {"project_id": PROJECT_A, "role_id": ROLE_ID, "user_id": OTHER_USER, "inherited": True}
    out = await run(app, "identity.role.grant", params)
    assert not out.is_error, out.payload
    assert [r.url for r in history(fake_cloud, "PUT")] == [url]


async def test_application_credential_delete(fake_cloud: FakeCloud) -> None:
    app = app_for(fake_cloud, "high")
    cred = "ac" * 16
    url = f"{AUTH_URL}/users/{USER_ID}/application_credentials/{cred}"
    body = {"application_credential": {"id": cred, "name": "ci", "secret": "never-shown"}}
    fake_cloud.mocker.get(url, json=body)
    fake_cloud.mocker.delete(url, status_code=204)
    out = await run(
        app, "identity.application_credential.delete", {"application_credential_id": cred}
    )
    assert not out.is_error, out.payload
    assert "never-shown" not in out.text
    assert [r.url for r in history(fake_cloud, "DELETE")] == [url]
