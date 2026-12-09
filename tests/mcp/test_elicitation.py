"""Human approval of confirmed HIGH-risk calls through MCP elicitation, in both protocol eras.

In the handshake era the server sends `elicitation/create` during the call; on 2026-07-28 it
returns `InputRequiredResult` and the client repeats the call with the answer. The mcp Client
drives both from the same elicitation callback.
"""

from __future__ import annotations

from typing import Any

import pytest
from mcp import Client, types

from tests.conftest import FakeCloud
from tests.unit.test_service_tools import CINDER, VOL, app_for, history, volume

pytestmark = pytest.mark.anyio

MODES = [("legacy", "2025-11-25"), ("auto", "2026-07-28")]


class Human:
    """An elicitation callback that records the questions and answers as told."""

    def __init__(self, action: str = "accept", approve: bool = True) -> None:
        self.action = action
        self.approve = approve
        self.questions: list[types.ElicitRequestParams] = []

    async def __call__(self, context: Any, params: types.ElicitRequestParams) -> types.ElicitResult:
        self.questions.append(params)
        content = {"approve": self.approve} if self.action == "accept" else None
        return types.ElicitResult(action=self.action, content=content)  # type: ignore[arg-type]


def mock_volume(cloud: FakeCloud) -> None:
    cloud.mocker.get(f"{CINDER}/volumes/{VOL}", json={"volume": volume()})
    cloud.mocker.get(f"{CINDER}/snapshots/detail", json={"snapshots": []})
    cloud.mocker.delete(f"{CINDER}/volumes/{VOL}", status_code=202)


async def preview_then_confirm(client: Client) -> tuple[str, types.CallToolResult]:
    first = await client.call_tool("delete_volume", {"volume_id": VOL})
    assert first.structured_content is not None, first
    token = first.structured_content["confirmation"]["token"]
    done = await client.call_tool("delete_volume", {"volume_id": VOL, "confirmation_token": token})
    return token, done


def payload(result: types.CallToolResult) -> Any:
    import json

    return result.structured_content or json.loads(result.content[0].text)  # type: ignore[union-attr]


@pytest.mark.parametrize(("mode", "version"), MODES)
async def test_approved_call_runs(fake_cloud: FakeCloud, mode: str, version: str) -> None:
    app = app_for(fake_cloud, "high")
    mock_volume(fake_cloud)
    human = Human()
    async with Client(app.server, mode=mode, elicitation_callback=human) as client:  # type: ignore[arg-type]
        assert client.protocol_version == version
        _, done = await preview_then_confirm(client)
    assert done.is_error is False, payload(done)
    assert len(human.questions) == 1
    question = human.questions[0]
    assert isinstance(question, types.ElicitRequestFormParams)
    assert "delete_volume" in question.message
    assert VOL in question.message
    assert not any("elicitation" in w for w in payload(done)["warnings"])
    assert len(history(fake_cloud, "DELETE", "/volumes/")) == 1


@pytest.mark.parametrize(
    ("action", "approve"), [("decline", True), ("cancel", True), ("accept", False)]
)
@pytest.mark.parametrize(("mode", "version"), MODES)
async def test_refusal_changes_nothing_and_spends_the_token(
    fake_cloud: FakeCloud, mode: str, version: str, action: str, approve: bool
) -> None:
    app = app_for(fake_cloud, "high")
    mock_volume(fake_cloud)
    async with Client(
        app.server,
        mode=mode,
        elicitation_callback=Human(action, approve),  # type: ignore[arg-type]
    ) as client:
        token, done = await preview_then_confirm(client)
        assert done.is_error is True
        assert payload(done)["error"]["category"] == "confirmation_declined"
        again = await client.call_tool(
            "delete_volume", {"volume_id": VOL, "confirmation_token": token}
        )
    assert payload(again)["error"]["category"] == "confirmation_invalid"
    assert not history(fake_cloud, "DELETE")


@pytest.mark.parametrize(("mode", "version"), MODES)
async def test_without_elicitation_the_token_alone_counts_with_a_warning(
    fake_cloud: FakeCloud, mode: str, version: str
) -> None:
    app = app_for(fake_cloud, "high")
    mock_volume(fake_cloud)
    async with Client(app.server, mode=mode) as client:  # type: ignore[arg-type]
        _, done = await preview_then_confirm(client)
    assert done.is_error is False, payload(done)
    assert any("does not support elicitation" in w for w in payload(done)["warnings"])
    assert len(history(fake_cloud, "DELETE", "/volumes/")) == 1


@pytest.mark.parametrize(("mode", "version"), MODES)
async def test_profile_can_require_elicitation(
    fake_cloud: FakeCloud, mode: str, version: str
) -> None:
    app = app_for(fake_cloud, "high", policy={"require_elicitation": True})
    mock_volume(fake_cloud)
    async with Client(app.server, mode=mode) as client:  # type: ignore[arg-type]
        _, done = await preview_then_confirm(client)
    assert payload(done)["error"]["category"] == "policy_denied"
    assert not history(fake_cloud, "DELETE")

    human = Human()
    async with Client(app.server, mode=mode, elicitation_callback=human) as client:  # type: ignore[arg-type]
        _, done = await preview_then_confirm(client)
    assert done.is_error is False, payload(done)
    assert len(history(fake_cloud, "DELETE", "/volumes/")) == 1


@pytest.mark.parametrize(("mode", "version"), MODES)
async def test_previews_and_reads_never_ask(fake_cloud: FakeCloud, mode: str, version: str) -> None:
    app = app_for(fake_cloud, "high")
    mock_volume(fake_cloud)
    human = Human()
    async with Client(app.server, mode=mode, elicitation_callback=human) as client:  # type: ignore[arg-type]
        await client.call_tool("delete_volume", {"volume_id": VOL})
        await client.call_tool("delete_volume", {"volume_id": VOL, "dry_run": True})
        await client.call_tool("list_clouds", {})
    assert human.questions == []
