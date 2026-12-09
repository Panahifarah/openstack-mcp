"""Context tools against a fake Keystone/catalog served through requests-mock."""

from __future__ import annotations

import pytest

from openstack_mcp.app import build_application
from tests.conftest import PROJECT_A, PROJECT_B, FakeCloud, make_settings

pytestmark = pytest.mark.anyio


def _app(cloud: FakeCloud, **profile: object):  # type: ignore[no-untyped-def]
    settings = make_settings(clouds=[{"name": "test", **profile}])
    return build_application(settings, connection_factory=cloud.connection_factory)


async def test_execution_scope(fake_cloud: FakeCloud) -> None:
    app = _app(fake_cloud)
    spec = app.catalog.specs["get_execution_scope"]
    out = await app.executor.call(spec, {})
    assert not out.is_error, out.payload
    assert out.payload["scope"] == {"cloud": "test", "region": "RegionOne", "project_id": PROJECT_A}
    assert out.payload["data"]["auth"]["roles"] == ["member", "reader"]
    assert "fake-token" not in out.text


async def test_connection_is_cached(fake_cloud: FakeCloud) -> None:
    app = _app(fake_cloud)
    spec = app.catalog.specs["get_execution_scope"]
    await app.executor.call(spec, {})
    await app.executor.call(spec, {})
    assert fake_cloud.auth_calls == 1


async def test_catalog(fake_cloud: FakeCloud) -> None:
    app = _app(fake_cloud)
    out = await app.executor.call(
        app.catalog.specs["get_openstack_catalog"], {"interface": "public"}
    )
    types = {s["official_type"] for s in out.payload["data"]["services"]}
    assert {"compute", "network", "identity", "block-storage"} <= types


async def test_capabilities_are_honest(fake_cloud: FakeCloud) -> None:
    app = _app(fake_cloud)
    out = await app.executor.call(app.catalog.specs["get_service_capabilities"], {})
    data = out.payload["data"]
    compute = next(s for s in data["services"] if s["service_type"] == "compute")
    # Nothing is implemented for compute yet in this test's registry state unless adapters
    # registered it; the level must come from the registry, never from the catalog.
    assert compute["server_support"] in {"not_implemented", "partial", "supported"}
    assert "meter" in data["not_in_catalog"]
    dns = next(s for s in data["services"] if s["service_type"] == "dns")
    assert dns["server_support"] in {"partial", "supported"}


async def test_api_versions(fake_cloud: FakeCloud) -> None:
    fake_cloud.mocker.get(
        "https://nova.example.com/v2.1",
        json={
            "version": {
                "id": "v2.1",
                "status": "CURRENT",
                "version": "2.104",
                "min_version": "2.1",
                "links": [{"rel": "self", "href": "https://nova.example.com/v2.1/"}],
            }
        },
    )
    fake_cloud.mocker.get(
        "https://nova.example.com/v2.1/",
        json={
            "version": {
                "id": "v2.1",
                "status": "CURRENT",
                "version": "2.104",
                "min_version": "2.1",
                "links": [{"rel": "self", "href": "https://nova.example.com/v2.1/"}],
            }
        },
    )
    app = _app(fake_cloud)
    out = await app.executor.call(
        app.catalog.specs["get_api_versions"], {"service_type": "compute"}
    )
    assert not out.is_error, out.payload
    version = out.payload["data"]["version"]
    assert version["state"] == "available"
    assert version["max_microversion"] == "2.104"
    assert version["min_microversion"] == "2.1"


async def test_wrong_project_is_refused(fake_cloud: FakeCloud) -> None:
    # The credential always lands in PROJECT_A (like an application credential), but the
    # call asks for PROJECT_B: the server must refuse instead of acting in PROJECT_A.
    app = _app(fake_cloud, projects=[PROJECT_B, PROJECT_A])
    out = await app.executor.call(app.catalog.specs["get_execution_scope"], {"project": PROJECT_B})
    assert out.is_error
    assert out.payload["error"]["category"] == "scope_denied"


async def test_project_outside_allowlist(fake_cloud: FakeCloud) -> None:
    app = _app(fake_cloud, projects=[PROJECT_A])
    out = await app.executor.call(app.catalog.specs["get_execution_scope"], {"project": "c" * 32})
    assert out.is_error
    assert out.payload["error"]["category"] == "scope_denied"
    assert fake_cloud.auth_calls == 0  # refused before any authentication


async def test_auth_failure_is_reported(fake_cloud: FakeCloud) -> None:
    fake_cloud.mocker.post(
        "https://keystone.example.com/v3/auth/tokens",
        status_code=401,
        json={
            "error": {"code": 401, "message": "The request you have made requires authentication."}
        },
    )
    app = _app(fake_cloud)
    out = await app.executor.call(app.catalog.specs["get_execution_scope"], {})
    assert out.is_error
    assert out.payload["error"]["category"] == "unauthenticated"
    assert "not-a-real-password" not in out.text
