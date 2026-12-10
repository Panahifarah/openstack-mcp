"""Magnum operations: cluster ownership, previews and the requests sent."""

from __future__ import annotations

import json
from typing import Any

import pytest

from tests.conftest import PROJECT_A, PROJECT_B, FakeCloud
from tests.unit.test_extended_tools import CLUSTER, MAGNUM, TEMPLATE, app
from tests.unit.test_octavia_ops import run
from tests.unit.test_service_tools import call, history

pytestmark = pytest.mark.anyio

KIND = "container-infrastructure-management"
CLUSTER_URL = f"{MAGNUM}/clusters/{CLUSTER}"


def cluster(project: str = PROJECT_A, **extra: Any) -> dict[str, Any]:
    body = {
        "uuid": CLUSTER,
        "name": "prod",
        "status": "CREATE_COMPLETE",
        "master_count": 1,
        "node_count": 3,
        "project_id": project,
    }
    return {**body, **extra}


async def test_create_sends_the_given_fields(fake_cloud: FakeCloud) -> None:
    application = app(fake_cloud, "medium")
    fake_cloud.mocker.post(f"{MAGNUM}/clusters", status_code=202, json={"uuid": CLUSTER})
    params = {
        "name": "prod",
        "cluster_template_id": TEMPLATE,
        "node_count": 3,
        "keypair": "k",
        "create_timeout": 60,
    }
    out = await run(application, f"{KIND}.cluster.create", params)
    assert out.payload["status"] == "accepted", out.payload
    assert out.payload["data"]["resource_id"] == CLUSTER
    assert out.payload["data"]["state"] == "CREATE_IN_PROGRESS"
    (request,) = history(fake_cloud, "POST", "/clusters")
    assert json.loads(request.body) == {
        "name": "prod",
        "cluster_template_id": TEMPLATE,
        "master_count": 1,
        "node_count": 3,
        "keypair": "k",
        "create_timeout": 60,
    }


@pytest.mark.parametrize("name", ["1prod", "pr od", "a" * 243])
async def test_create_refuses_bad_names(fake_cloud: FakeCloud, name: str) -> None:
    application = app(fake_cloud, "medium")
    params = {"name": name, "cluster_template_id": TEMPLATE}
    out = await run(application, f"{KIND}.cluster.create", params)
    assert out.payload["error"]["category"] == "invalid_argument", out.payload
    assert not history(fake_cloud, "POST", MAGNUM)


async def test_grow_preview_has_no_warning(fake_cloud: FakeCloud) -> None:
    application = app(fake_cloud, "high")
    fake_cloud.mocker.get(CLUSTER_URL, json=cluster())
    out = await call(
        application,
        "execute_service_operation",
        {
            "operation": f"{KIND}.cluster.resize",
            "params": {"cluster_id": CLUSTER, "node_count": 5},
        },
    )
    assert out.payload["status"] == "preview", out.payload
    assert out.payload["preview"]["dependencies"] == [
        "status: CREATE_COMPLETE",
        "1 master(s), 3 worker node(s)",
    ]


async def test_resize_sends_the_node_count(fake_cloud: FakeCloud) -> None:
    application = app(fake_cloud, "high")
    fake_cloud.mocker.get(CLUSTER_URL, json=cluster())
    fake_cloud.mocker.patch(CLUSTER_URL, status_code=202, json={"uuid": CLUSTER})
    params = {"cluster_id": CLUSTER, "node_count": 5}
    out = await run(application, f"{KIND}.cluster.resize", params)
    assert out.payload["status"] == "accepted", out.payload
    assert out.payload["data"]["detail"] == {"node_count": 5, "previous_node_count": 3}
    (request,) = history(fake_cloud, "PATCH", CLUSTER_URL)
    assert json.loads(request.body) == [{"op": "replace", "path": "/node_count", "value": 5}]


async def test_resize_to_the_same_count_is_refused(fake_cloud: FakeCloud) -> None:
    application = app(fake_cloud, "high")
    fake_cloud.mocker.get(CLUSTER_URL, json=cluster())
    params = {"cluster_id": CLUSTER, "node_count": 3}
    out = await run(application, f"{KIND}.cluster.resize", params)
    assert out.payload["error"]["category"] == "invalid_argument", out.payload
    assert not history(fake_cloud, "PATCH")


async def test_delete_sends_delete(fake_cloud: FakeCloud) -> None:
    application = app(fake_cloud, "high")
    fake_cloud.mocker.get(CLUSTER_URL, json=cluster())
    fake_cloud.mocker.delete(CLUSTER_URL, status_code=204)
    out = await run(application, f"{KIND}.cluster.delete", {"cluster_id": CLUSTER})
    assert out.payload["status"] == "accepted", out.payload
    assert out.payload["data"]["state"] == "DELETE_IN_PROGRESS"
    assert len(history(fake_cloud, "DELETE", CLUSTER_URL)) == 1


@pytest.mark.parametrize("action", ["resize", "delete"])
async def test_foreign_cluster_is_refused(fake_cloud: FakeCloud, action: str) -> None:
    application = app(fake_cloud, "high")
    fake_cloud.mocker.get(CLUSTER_URL, json=cluster(PROJECT_B))
    params: dict[str, Any] = {"cluster_id": CLUSTER}
    if action == "resize":
        params["node_count"] = 1
    out = await run(application, f"{KIND}.cluster.{action}", params)
    assert out.payload["error"]["category"] == "scope_denied", out.payload
    assert not history(fake_cloud, "PATCH")
    assert not history(fake_cloud, "DELETE")
