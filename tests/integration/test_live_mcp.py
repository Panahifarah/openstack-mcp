"""The live cloud through real MCP transports: the server as a subprocess, a real MCP client.

Covers what tests/integration/test_live.py cannot: tool listing and calls over stdio and
Streamable HTTP (bearer authentication), structured results, and human approval through
elicitation in both protocol eras, approving and declining a real HIGH-risk deletion.
"""

from __future__ import annotations

import json
import os
import secrets
import socket
import subprocess
import sys
import time
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import anyio
import pytest
from mcp import Client, StdioServerParameters, types

from tests.integration.conftest import CLOUD, PREFIX

pytestmark = pytest.mark.anyio

MODES = [("legacy", "2025-11-25"), ("auto", "2026-07-28")]


def server_env(**extra: str) -> dict[str, str]:
    keep = ("PATH", "HOME", "OS_CLIENT_CONFIG_FILE")
    env = {k: os.environ[k] for k in keep if k in os.environ}
    return {
        **env,
        "OS_CLOUD": CLOUD,
        "OPENSTACK_MCP_READ_ONLY": "false",
        "OPENSTACK_MCP_MAX_RISK": "high",
        "OPENSTACK_MCP_ALLOW_INSECURE": os.environ.get("OPENSTACK_MCP_IT_ALLOW_INSECURE", "false"),
        **extra,
    }


class Human:
    def __init__(self, approve: bool) -> None:
        self.approve = approve
        self.questions: list[str] = []

    async def __call__(self, context: Any, params: types.ElicitRequestParams) -> types.ElicitResult:
        self.questions.append(params.message)
        return types.ElicitResult(action="accept", content={"approve": self.approve})


def payload(result: types.CallToolResult) -> Any:
    return result.structured_content or json.loads(result.content[0].text)  # type: ignore[union-attr]


@asynccontextmanager
async def stdio_client(mode: str, human: Human) -> AsyncGenerator[Client]:
    params = StdioServerParameters(
        command=sys.executable, args=["-m", "openstack_mcp"], env=server_env()
    )
    async with Client(params, mode=mode, elicitation_callback=human) as client:  # type: ignore[arg-type]
        yield client


def _spawn(env: dict[str, str]) -> subprocess.Popen[bytes]:
    return subprocess.Popen(
        [sys.executable, "-m", "openstack_mcp"], env=env, stderr=subprocess.DEVNULL
    )


@asynccontextmanager
async def http_client(mode: str, human: Human, tmp: Path, **extra: str) -> AsyncGenerator[Client]:
    from mcp.client.streamable_http import create_mcp_http_client, streamable_http_client

    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    token = secrets.token_urlsafe(32)
    token_file = tmp / "bearer"
    token_file.write_text(token)
    token_file.chmod(0o600)
    env = server_env(
        OPENSTACK_MCP_TRANSPORT="streamable-http",
        OPENSTACK_MCP_HTTP_PORT=str(port),
        OPENSTACK_MCP_HTTP_BEARER_TOKEN_FILE=str(token_file),
        **extra,
    )
    proc = _spawn(env)
    try:
        deadline = time.monotonic() + 30
        while True:
            try:
                socket.create_connection(("127.0.0.1", port), timeout=0.2).close()
                break
            except OSError:
                if time.monotonic() > deadline:
                    raise RuntimeError("HTTP server did not start") from None
                await anyio.sleep(0.1)
        http = create_mcp_http_client(headers={"Authorization": f"Bearer {token}"})
        async with http:
            transport = streamable_http_client(f"http://127.0.0.1:{port}/mcp", http_client=http)
            async with Client(transport, mode=mode, elicitation_callback=human) as client:  # type: ignore[arg-type]
                yield client
    finally:
        proc.terminate()
        proc.wait(timeout=10)


async def exercise(client: Client, human: Human, tag: str) -> None:
    tools = {t.name: t for t in (await client.list_tools()).tools}
    assert {"get_execution_scope", "list_servers", "execute_service_operation"} <= set(tools)
    assert tools["list_servers"].output_schema is not None

    scope = await client.call_tool("get_execution_scope", {})
    assert scope.is_error is False, payload(scope)
    assert payload(scope)["scope"]["project_id"]

    servers = await client.call_tool("list_servers", {"limit": 5})
    assert servers.is_error is False, payload(servers)
    assert servers.structured_content is not None  # structured output over the wire

    name = f"{PREFIX}-mcp-{tag}"
    made = await client.call_tool(
        "execute_service_operation",
        {"operation": "network.security_group.create", "params": {"name": name}},
    )
    assert made.is_error is False, payload(made)
    sg_id = payload(made)["data"]["resource_id"]
    delete = {"operation": "network.security_group.delete", "params": {"security_group_id": sg_id}}

    async def confirmed() -> types.CallToolResult:
        preview = await client.call_tool("execute_service_operation", delete)
        assert payload(preview)["status"] == "preview", payload(preview)
        token = payload(preview)["confirmation"]["token"]
        return await client.call_tool(
            "execute_service_operation", {**delete, "confirmation_token": token}
        )

    async def exists() -> bool:
        listed = await client.call_tool("list_security_groups", {"name": name})
        return bool(payload(listed)["data"]["items"])

    # Declined: nothing happens, the security group is still there.
    human.approve = False
    refused = await confirmed()
    assert refused.is_error is True
    assert payload(refused)["error"]["category"] == "confirmation_declined"
    assert await exists()

    # Approved: the deletion runs.
    human.approve = True
    done = await confirmed()
    assert done.is_error is False, payload(done)
    assert not await exists()
    assert len(human.questions) == 2
    assert all(sg_id in q for q in human.questions)


@pytest.mark.parametrize(("mode", "version"), MODES)
async def test_stdio_live(mode: str, version: str) -> None:
    human = Human(approve=True)
    async with stdio_client(mode, human) as client:
        assert client.protocol_version == version
        await exercise(client, human, f"stdio-{mode}")


@pytest.mark.parametrize(
    ("mode", "version", "stateless"),
    [("legacy", "2025-11-25", "false"), ("auto", "2026-07-28", "true")],
)
async def test_http_live(mode: str, version: str, stateless: str, tmp_path: Path) -> None:
    """Asked over HTTP: sessions for 2025-11-25, the default stateless mode for 2026-07-28."""
    human = Human(approve=True)
    async with http_client(mode, human, tmp_path, OPENSTACK_MCP_HTTP_STATELESS=stateless) as client:
        assert client.protocol_version == version
        await exercise(client, human, f"http-{mode}")


@pytest.mark.parametrize("require", ["false", "true"])
async def test_http_stateless_legacy_cannot_ask(require: str, tmp_path: Path) -> None:
    """Default stateless HTTP and a 2025-11-25 client: no back channel, so nobody is asked."""
    human = Human(approve=False)  # would refuse, if it were asked
    extra = {"OPENSTACK_MCP_REQUIRE_ELICITATION": require}
    async with http_client("legacy", human, tmp_path, **extra) as client:
        name = f"{PREFIX}-mcp-stateless-{require}"
        made = await client.call_tool(
            "execute_service_operation",
            {"operation": "network.security_group.create", "params": {"name": name}},
        )
        assert made.is_error is False, payload(made)
        sg_id = payload(made)["data"]["resource_id"]
        delete = {
            "operation": "network.security_group.delete",
            "params": {"security_group_id": sg_id},
        }
        token = payload(await client.call_tool("execute_service_operation", delete))[
            "confirmation"
        ]["token"]
        out = await client.call_tool(
            "execute_service_operation", {**delete, "confirmation_token": token}
        )
        assert human.questions == []
        listed = await client.call_tool("list_security_groups", {"name": name})
        still_there = bool(payload(listed)["data"]["items"])
    if require == "true":
        assert payload(out)["error"]["category"] == "policy_denied", payload(out)
        assert still_there  # the session-end sweep removes it
    else:
        assert out.is_error is False, payload(out)
        assert any("elicitation" in w for w in payload(out)["warnings"])
        assert not still_there
