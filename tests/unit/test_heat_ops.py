"""Heat operations: template screening, stack ownership, waiting and the requests sent."""

from __future__ import annotations

from typing import Any

import pytest

from openstack_mcp.services import base
from openstack_mcp.services.orchestration import parse_template
from tests.conftest import PROJECT_A, PROJECT_B, FakeCloud
from tests.unit.test_extended_tools import HEAT, STACK, app
from tests.unit.test_octavia_ops import run
from tests.unit.test_service_tools import call, history

pytestmark = pytest.mark.anyio

STACK_URL = f"{HEAT}/stacks/{STACK}"
VERSION = "heat_template_version: 2021-04-16\n"


@pytest.fixture(autouse=True)
def no_sleep(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(base.time, "sleep", lambda s: None)


def stack(status: str = "CREATE_COMPLETE", project: str = PROJECT_A, **extra: Any) -> Any:
    body = {
        "id": STACK,
        "stack_name": "app",
        "stack_status": status,
        "stack_status_reason": extra.pop("reason", ""),
        "parameters": {"OS::project_id": project, "db_password": "hunter2"},
    }
    return {"json": {"stack": {**body, **extra}}}


# ------------------------------------------------------------------------------- screening


@pytest.mark.parametrize(
    ("resources", "message"),
    [
        ("  img:\n    type: OS::Glance::WebImage\n    properties: {location: 'https://x/i'}\n",
         "WebImage"),
        ("  s:\n    type: OS::Heat::Stack\n    properties:\n      template: x\n"
         "      context: {region_name: RegionTwo}\n", "context"),
        ("  s:\n    type: OS::Heat::Stack\n    properties:\n      template: x\n"
         "      context: {credential_secret_id: abc}\n", "context"),
        ("  s:\n    type: OS::Heat::Stack\n    properties:\n      template: x\n"
         "      context: {insecure: true}\n", "context"),
        ("  s:\n    type: OS::Heat::Stack\n    properties:\n      template: x\n"
         "      context: {get_param: ctx}\n", "context"),
        ("  - a\n", "mapping"),
    ],
)  # fmt: skip
def test_template_refuses_remote_fetches_and_contexts(resources: str, message: str) -> None:
    with pytest.raises(ValueError, match=message):
        parse_template(f"{VERSION}resources:\n{resources}")


def test_nested_stack_without_context_is_allowed() -> None:
    template = parse_template(
        f"{VERSION}resources:\n  s:\n    type: OS::Heat::Stack\n"
        "    properties: {template: x, parameters: {a: 1}}\n  v: ~\n"
    )
    assert template["resources"]["s"]["type"] == "OS::Heat::Stack"


# ------------------------------------------------------------------------------- create


async def test_create_waits_until_complete(fake_cloud: FakeCloud) -> None:
    application = app(fake_cloud, "high")
    fake_cloud.mocker.post(f"{HEAT}/validate", json={"Parameters": {}})
    fake_cloud.mocker.post(f"{HEAT}/stacks", status_code=201, json={"stack": {"id": STACK}})
    fake_cloud.mocker.get(
        STACK_URL, [stack("CREATE_IN_PROGRESS"), stack("CREATE_IN_PROGRESS"), stack()]
    )
    template = f"{VERSION}resources:\n  v: {{type: OS::Heat::Value, properties: {{value: 1}}}}\n"
    params = {
        "name": "app",
        "template": template,
        "parameters": {"size": 2},
        "timeout_mins": 10,
        "wait": True,
    }
    out = await run(application, "orchestration.stack.create", params)
    assert out.payload["status"] == "completed", out.payload
    assert out.payload["data"]["state"] == "CREATE_COMPLETE"
    (request,) = history(fake_cloud, "POST", f"{HEAT}/stacks")
    body = request.json()
    assert body["stack_name"] == "app"
    assert body["parameters"] == {"size": 2}
    assert body["timeout_mins"] == 10
    assert body["disable_rollback"] is True
    assert body["template"]["resources"]["v"]["type"] == "OS::Heat::Value"
    assert "hunter2" not in out.text


async def test_create_failure_is_a_conflict(fake_cloud: FakeCloud) -> None:
    application = app(fake_cloud, "high")
    fake_cloud.mocker.post(f"{HEAT}/validate", json={"Parameters": {}})
    fake_cloud.mocker.post(f"{HEAT}/stacks", status_code=201, json={"stack": {"id": STACK}})
    fake_cloud.mocker.get(
        STACK_URL,
        [stack("CREATE_IN_PROGRESS"), stack("CREATE_FAILED", reason="Quota exceeded")],
    )
    template = f"{VERSION}resources: {{}}\n"
    params = {"name": "app", "template": template, "wait": True}
    out = await run(application, "orchestration.stack.create", params)
    assert out.payload["error"]["category"] == "conflict", out.payload
    assert "CREATE_FAILED: Quota exceeded" in out.payload["error"]["message"]
    # polling stops at the failure: one read after the create, one poll
    assert len(history(fake_cloud, "GET", STACK_URL)) == 2


# ------------------------------------------------------------------------------- delete


async def test_delete_preview_counts_resource_types(fake_cloud: FakeCloud) -> None:
    application = app(fake_cloud, "high")
    fake_cloud.mocker.get(STACK_URL, **stack())
    rows = [{"resource_type": "OS::Nova::Server"}] * 2 + [{"resource_type": "OS::Cinder::Volume"}]
    fake_cloud.mocker.get(f"{HEAT}/stacks/app/{STACK}/resources", json={"resources": rows})
    out = await call(
        application,
        "execute_service_operation",
        {"operation": "orchestration.stack.delete", "params": {"stack_id": STACK}},
    )
    assert out.payload["status"] == "preview", out.payload
    deps = out.payload["preview"]["dependencies"]
    assert deps == ["status: CREATE_COMPLETE", "2 x OS::Nova::Server", "1 x OS::Cinder::Volume"]


async def test_delete_waits_until_gone(fake_cloud: FakeCloud) -> None:
    application = app(fake_cloud, "high")

    def lookup(request: Any, context: Any) -> dict[str, Any]:
        if history(fake_cloud, "DELETE", HEAT):
            context.status_code = 404
            return {}
        return stack()["json"]

    fake_cloud.mocker.get(STACK_URL, json=lookup)
    fake_cloud.mocker.get(f"{HEAT}/stacks/app/{STACK}/resources", json={"resources": []})
    fake_cloud.mocker.delete(f"{HEAT}/stacks/app/{STACK}", status_code=204)
    fake_cloud.mocker.delete(STACK_URL, status_code=204)
    out = await run(application, "orchestration.stack.delete", {"stack_id": STACK, "wait": True})
    assert out.payload["status"] == "completed", out.payload
    assert out.payload["data"]["state"] == "DELETE_COMPLETE"


async def test_delete_failure_is_a_conflict(fake_cloud: FakeCloud) -> None:
    application = app(fake_cloud, "high")
    fake_cloud.mocker.get(
        STACK_URL,
        [stack()] * 3 + [stack("DELETE_FAILED", reason="volume in use")],
    )
    fake_cloud.mocker.get(f"{HEAT}/stacks/app/{STACK}/resources", json={"resources": []})
    fake_cloud.mocker.delete(f"{HEAT}/stacks/app/{STACK}", status_code=204)
    fake_cloud.mocker.delete(STACK_URL, status_code=204)
    out = await run(application, "orchestration.stack.delete", {"stack_id": STACK, "wait": True})
    assert out.payload["error"]["category"] == "conflict", out.payload
    assert "volume in use" in out.payload["error"]["message"]
    # preview: target and dependencies; execution: target and the stack; then one poll
    assert len(history(fake_cloud, "GET", STACK_URL)) == 5


async def test_foreign_stack_delete_is_refused(fake_cloud: FakeCloud) -> None:
    application = app(fake_cloud, "high")
    fake_cloud.mocker.get(STACK_URL, **stack(project=PROJECT_B))
    out = await run(application, "orchestration.stack.delete", {"stack_id": STACK})
    assert out.payload["error"]["category"] == "scope_denied", out.payload
    assert not history(fake_cloud, "DELETE", HEAT)


# ------------------------------------------------------------------------------- actions


@pytest.mark.parametrize(
    ("action", "body"),
    [("suspend", {"suspend": None}), ("resume", {"resume": None}), ("check", {"check": ""})],
)
async def test_stack_actions_are_accepted(
    fake_cloud: FakeCloud, action: str, body: dict[str, Any]
) -> None:
    application = app(fake_cloud, "high")
    fake_cloud.mocker.get(STACK_URL, **stack(f"{action.upper()}_IN_PROGRESS"))
    fake_cloud.mocker.get(f"{HEAT}/stacks/app/{STACK}/resources", json={"resources": []})
    fake_cloud.mocker.post(f"{HEAT}/stacks/app/{STACK}/actions", status_code=201)
    fake_cloud.mocker.post(f"{STACK_URL}/actions", status_code=201)
    out = await run(application, f"orchestration.stack.{action}", {"stack_id": STACK})
    assert out.payload["status"] == "accepted", out.payload
    assert out.payload["data"]["state"] == f"{action.upper()}_IN_PROGRESS"
    (request,) = history(fake_cloud, "POST", "/actions")
    assert request.json() == body


async def test_foreign_stack_action_is_refused(fake_cloud: FakeCloud) -> None:
    application = app(fake_cloud, "high")
    fake_cloud.mocker.get(STACK_URL, **stack(project=PROJECT_B))
    out = await run(application, "orchestration.stack.suspend", {"stack_id": STACK})
    assert out.payload["error"]["category"] == "scope_denied", out.payload
    assert not history(fake_cloud, "POST", "/actions")
