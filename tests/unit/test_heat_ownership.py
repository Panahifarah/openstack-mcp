"""Heat stacks stay inside the call's project, although Heat itself does not scope admins.

Heat returns other projects' stacks to an admin, by ID and in the list. Ownership comes from the
built-in parameter OS::project_id (the stored stack tenant) and from the "project" key Heat adds
to list rows for admin callers. See services/orchestration.py.
"""

from __future__ import annotations

from typing import Any

import pytest

from openstack_mcp.services import base
from tests.conftest import PROJECT_A, PROJECT_B, FakeCloud
from tests.unit.test_extended_tools import HEAT, STACK, app
from tests.unit.test_service_tools import history

pytestmark = pytest.mark.anyio


def stack(project: str = PROJECT_A, status: str = "CREATE_COMPLETE") -> dict[str, Any]:
    return {
        "stack": {
            "id": STACK,
            "stack_name": "app",
            "stack_status": status,
            "parameters": {"OS::project_id": project, "OS::stack_name": "app"},
        }
    }


async def call(application: Any, tool: str, args: dict[str, Any]) -> Any:
    return await application.executor.call(application.catalog.specs[tool], args)


async def delete(application: Any, params: dict[str, Any], **extra: Any) -> Any:
    args = {"operation": "orchestration.stack.delete", "params": params, **extra}
    return await call(application, "execute_service_operation", args)


async def test_foreign_stack_is_refused_for_reads(fake_cloud: FakeCloud) -> None:
    application = app(fake_cloud)
    fake_cloud.mocker.get(f"{HEAT}/stacks/{STACK}", json=stack(PROJECT_B))
    shown = await call(application, "get_stack", {"stack_id": STACK})
    assert shown.payload["error"]["category"] == "scope_denied", shown.payload
    # A handler's error reports the authenticated scope, like a success does.
    assert shown.payload["scope"]["project_id"] == PROJECT_A
    for resource in ("orchestration.stack_resource", "orchestration.stack_event"):
        listed = await call(
            application, "list_resources", {"resource": resource, "parent_id": STACK}
        )
        assert listed.payload["error"]["category"] == "scope_denied", (resource, listed.payload)
    assert not history(fake_cloud, "GET", "/resources")
    assert not history(fake_cloud, "GET", "/events")


async def test_admin_list_rows_of_other_projects_are_dropped(fake_cloud: FakeCloud) -> None:
    application = app(fake_cloud)
    rows = [
        {"id": STACK, "stack_name": "mine", "stack_status": "CREATE_COMPLETE",
         "project": PROJECT_A},
        {"id": "3" * 8 + "-0000-0000-0000-000000000002", "stack_name": "theirs",
         "stack_status": "CREATE_COMPLETE", "project": PROJECT_B},
        {"id": "3" * 8 + "-0000-0000-0000-000000000003", "stack_name": "unmarked",
         "stack_status": "CREATE_COMPLETE"},
    ]  # fmt: skip

    def respond(request: Any, context: Any) -> dict[str, Any]:
        return {"stacks": [] if "marker" in request.qs else rows}

    fake_cloud.mocker.get(f"{HEAT}/stacks", json=respond)
    out = await call(application, "list_stacks", {})
    assert not out.is_error, out.payload
    names = sorted(item["name"] for item in out.payload["data"]["items"])
    assert names == ["mine", "unmarked"]  # rows without "project" come from a scoped list
    assert "theirs" not in out.text


async def test_foreign_stack_cannot_be_deleted(fake_cloud: FakeCloud) -> None:
    application = app(fake_cloud, "high")
    fake_cloud.mocker.get(f"{HEAT}/stacks/{STACK}", json=stack(PROJECT_B))
    out = await delete(application, {"stack_id": STACK})
    assert out.payload["error"]["category"] == "scope_denied", out.payload
    assert not history(fake_cloud, "DELETE")


def mock_delete(cloud: FakeCloud, after_delete: Any) -> None:
    cloud.mocker.get(f"{HEAT}/stacks/app/{STACK}/resources", json={"resources": []})
    cloud.mocker.get(
        f"{HEAT}/stacks/{STACK}", [{"json": stack()}, {"json": stack()}, *after_delete]
    )
    cloud.mocker.delete(f"{HEAT}/stacks/app/{STACK}", status_code=204)
    cloud.mocker.delete(f"{HEAT}/stacks/{STACK}", status_code=204)


async def preview_and_delete(application: Any) -> Any:
    params = {"stack_id": STACK, "wait": True}  # a token covers exactly these arguments
    preview = await delete(application, params)
    assert preview.payload["status"] == "preview", preview.payload
    token = preview.payload["confirmation"]["token"]
    return await delete(application, params, confirmation_token=token)


async def test_delete_waits_until_the_stack_is_gone(
    fake_cloud: FakeCloud, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(base.time, "sleep", lambda s: None)
    application = app(fake_cloud, "high")
    gone = {"status_code": 404, "json": {"error": {"message": "not found"}}}
    in_progress = {"json": stack(status="DELETE_IN_PROGRESS")}
    mock_delete(fake_cloud, [{"json": stack()}, in_progress, gone])
    out = await preview_and_delete(application)
    assert not out.is_error, out.payload
    assert out.payload["data"]["final"] is True
    assert out.payload["data"]["state"] == "DELETE_COMPLETE"
    assert len(history(fake_cloud, "DELETE")) == 1


async def test_delete_failure_is_reported(
    fake_cloud: FakeCloud, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(base.time, "sleep", lambda s: None)
    application = app(fake_cloud, "high")
    failed = stack(status="DELETE_FAILED")
    failed["stack"]["stack_status_reason"] = "Resource DELETE failed: port in use"
    mock_delete(fake_cloud, [{"json": stack()}, {"json": failed}])
    out = await preview_and_delete(application)
    assert out.payload["error"]["category"] == "conflict", out.payload
    assert "port in use" in out.payload["error"]["message"]


async def test_ownership_is_checked_again_at_execution(fake_cloud: FakeCloud) -> None:
    application = app(fake_cloud, "high")
    fake_cloud.mocker.get(f"{HEAT}/stacks/app/{STACK}/resources", json={"resources": []})
    fake_cloud.mocker.get(f"{HEAT}/stacks/{STACK}", json=stack())
    preview = await delete(application, {"stack_id": STACK})
    token = preview.payload["confirmation"]["token"]
    fake_cloud.mocker.get(f"{HEAT}/stacks/{STACK}", json=stack(PROJECT_B))
    out = await delete(application, {"stack_id": STACK}, confirmation_token=token)
    assert out.payload["error"]["category"] == "scope_denied", out.payload
    assert not history(fake_cloud, "DELETE")
