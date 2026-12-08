"""The server as an MCP client sees it, in both protocol eras."""

from __future__ import annotations

import pytest
from mcp import Client

from openstack_mcp.app import build_application
from openstack_mcp.mcp.server import load_instructions
from tests.conftest import PROJECT_A, PROJECT_B, make_settings

pytestmark = pytest.mark.anyio

MODES = [("legacy", "2025-11-25"), ("auto", "2026-07-28")]


def _app(**overrides: object):  # type: ignore[no-untyped-def]
    return build_application(make_settings(**overrides), connection_factory=lambda p, r: None)


@pytest.mark.parametrize(("mode", "version"), MODES)
async def test_list_and_call(mode: str, version: str) -> None:
    app = _app()
    async with Client(app.server, mode=mode) as client:  # type: ignore[arg-type]
        assert client.protocol_version == version
        tools = (await client.list_tools()).tools
        names = [t.name for t in tools]
        assert names == sorted(names)  # deterministic order
        for tool in tools:
            assert tool.annotations is not None
            assert tool.annotations.read_only_hint is True
            assert tool.input_schema.get("additionalProperties") is False
            assert tool.output_schema is not None
        result = await client.call_tool("list_clouds", {})
        assert result.is_error is False
        assert result.structured_content is not None
        assert result.structured_content["status"] == "ok"


@pytest.mark.parametrize(("mode", "version"), MODES)
async def test_errors_are_tool_errors(mode: str, version: str) -> None:
    app = _app()
    async with Client(app.server, mode=mode) as client:  # type: ignore[arg-type]
        bad = await client.call_tool("list_clouds", {"unexpected": True})
        assert bad.is_error is True
        unknown = await client.call_tool("drop_database", {})
        assert unknown.is_error is True


async def test_scope_enums_in_schema() -> None:
    app = _app(
        clouds=[
            {"name": "prod", "regions": ["R1", "R2"], "projects": [PROJECT_A]},
            {"name": "lab", "projects": [PROJECT_B]},
        ]
    )
    async with Client(app.server) as client:
        tools = {t.name: t for t in (await client.list_tools()).tools}
    props = tools["get_execution_scope"].input_schema["properties"]
    cloud_enum = next(b["enum"] for b in props["cloud"]["anyOf"] if b.get("type") == "string")
    assert cloud_enum == ["prod", "lab"]
    region_enum = next(b["enum"] for b in props["region"]["anyOf"] if b.get("type") == "string")
    assert region_enum == ["R1", "R2"]
    # list_clouds takes no scope at all
    assert tools["list_clouds"].input_schema.get("properties", {}) == {}


async def test_single_cloud_hides_scope_arguments() -> None:
    app = _app()
    async with Client(app.server) as client:
        tools = {t.name: t for t in (await client.list_tools()).tools}
    props = tools["get_execution_scope"].input_schema.get("properties", {})
    assert "cloud" not in props
    assert "region" not in props
    assert "project" not in props


async def test_instructions() -> None:
    app = _app()
    async with Client(app.server, mode="legacy") as client:  # type: ignore[arg-type]
        assert client.instructions == load_instructions()


def test_instructions_size_and_names() -> None:
    text = load_instructions()
    assert len(text) < 4096
    app = _app()
    for name in ("list_clouds", "get_service_capabilities"):
        assert name in text
        assert name in app.catalog.specs
