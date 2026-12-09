"""Real transports: stdio subprocess and Streamable HTTP with bearer authentication."""

from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from collections.abc import Iterator
from pathlib import Path

import pytest
from mcp import Client, StdioServerParameters

pytestmark = pytest.mark.anyio

BASE_ENV = {"OS_CLOUD": "test", "PATH": os.environ.get("PATH", "")}


def _post(url: str, headers: dict[str, str]) -> int:
    body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/list"}).encode()
    request = urllib.request.Request(  # noqa: S310 - loopback test server
        url,
        data=body,
        method="POST",
        headers={
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
            **headers,
        },
    )
    try:
        with urllib.request.urlopen(request, timeout=10) as response:  # noqa: S310
            return int(response.status)
    except urllib.error.HTTPError as exc:
        return exc.code


@pytest.mark.parametrize("mode", ["legacy", "auto"])
async def test_stdio(mode: str) -> None:
    params = StdioServerParameters(
        command=sys.executable, args=["-m", "openstack_mcp"], env=BASE_ENV
    )
    async with Client(params, mode=mode) as client:  # type: ignore[arg-type]
        tools = (await client.list_tools()).tools
        assert "list_clouds" in [t.name for t in tools]
        result = await client.call_tool("list_clouds", {})
        assert result.is_error is False


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port: int = s.getsockname()[1]
        return port


@pytest.fixture
def http_server(tmp_path: Path) -> Iterator[tuple[str, str]]:
    port = _free_port()
    token = "test-bearer-" + "z" * 24
    token_file = tmp_path / "token"
    token_file.write_text(token)
    env = {
        **BASE_ENV,
        "OPENSTACK_MCP_TRANSPORT": "streamable-http",
        "OPENSTACK_MCP_HTTP_PORT": str(port),
        "OPENSTACK_MCP_HTTP_BEARER_TOKEN_FILE": str(token_file),
    }
    proc = subprocess.Popen(
        [sys.executable, "-m", "openstack_mcp"],
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    url = f"http://127.0.0.1:{port}/mcp"
    try:
        deadline = time.monotonic() + 20
        while time.monotonic() < deadline:
            try:
                with socket.create_connection(("127.0.0.1", port), timeout=0.2):
                    break
            except OSError:
                time.sleep(0.1)
        else:
            raise RuntimeError("HTTP server did not start")
        yield url, token
    finally:
        proc.terminate()
        proc.wait(timeout=10)


async def test_http_requires_bearer(http_server: tuple[str, str]) -> None:
    url, _ = http_server
    assert _post(url, {}) == 401


async def test_http_rejects_wrong_bearer(http_server: tuple[str, str]) -> None:
    url, _ = http_server
    assert _post(url, {"Authorization": "Bearer wrong-token"}) == 401


async def test_http_rejects_foreign_host_header(http_server: tuple[str, str]) -> None:
    url, token = http_server
    status = _post(url, {"Authorization": f"Bearer {token}", "Host": "evil.example.com"})
    assert status in (400, 403, 421)


async def test_http_with_bearer(http_server: tuple[str, str]) -> None:
    url, token = http_server
    from mcp.client.streamable_http import create_mcp_http_client

    http = create_mcp_http_client(headers={"Authorization": f"Bearer {token}"})
    async with http:
        from mcp.client.streamable_http import streamable_http_client

        transport = streamable_http_client(url, http_client=http)
        async with Client(transport) as client:  # type: ignore[arg-type]
            tools = (await client.list_tools()).tools
            assert "list_clouds" in [t.name for t in tools]
            result = await client.call_tool("list_clouds", {})
            assert result.is_error is False


def test_stdio_exits_on_sigterm() -> None:
    """A stdio server must stop on SIGTERM (container PID 1, clients that signal)."""
    import signal

    proc = subprocess.Popen(
        [sys.executable, "-m", "openstack_mcp"],
        env=BASE_ENV,
        stdin=subprocess.PIPE,  # kept open: only the signal may end it
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    try:
        time.sleep(2)
        assert proc.poll() is None, proc.stderr.read() if proc.stderr else ""
        proc.send_signal(signal.SIGTERM)
        assert proc.wait(timeout=10) == 0
    finally:
        if proc.poll() is None:
            proc.kill()
