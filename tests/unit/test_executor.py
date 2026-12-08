"""Executor behaviour with synthetic tools: confirmation flow, dry-run, limits, audit."""

from __future__ import annotations

import json
import logging
import time
from typing import Any

import pytest
from pydantic import BaseModel, ConfigDict

from openstack_mcp.app import build_application
from openstack_mcp.core.execution import ExecutionContext
from openstack_mcp.security.policy import Risk
from openstack_mcp.tools.spec import ConfirmArgs, DryRunArgs, Preview, Target, ToolSpec
from tests.conftest import make_settings

pytestmark = pytest.mark.anyio


class FakeConn:
    current_project_id = "a" * 32
    deleted: list[str]

    def __init__(self) -> None:
        self.deleted = []

    def connect_as(self, **kwargs: Any) -> FakeConn:
        return self


class DeleteArgs(ConfirmArgs):
    thing_id: str


class Done(BaseModel):
    id: str


def _delete(ctx: ExecutionContext, args: DeleteArgs) -> Done:
    ctx.conn.deleted.append(args.thing_id)
    ctx.targets.append(args.thing_id)
    return Done(id=args.thing_id)


def _preview(ctx: ExecutionContext, args: DeleteArgs) -> Preview:
    return Preview(
        action="delete thing",
        risk="high",
        targets=[Target(type="thing", id=args.thing_id)],
        consequences=["The thing is gone forever."],
    )


DELETE = ToolSpec(
    name="delete_thing",
    title="Delete a thing",
    description="Delete a thing.",
    input_model=DeleteArgs,
    output_model=Done,
    risk=Risk.HIGH,
    toolset="compute",
    handler=_delete,
    preview=_preview,
)


class TagArgs(DryRunArgs):
    thing_id: str


TAG = ToolSpec(
    name="tag_thing",
    title="Tag a thing",
    description="Tag a thing.",
    input_model=TagArgs,
    output_model=Done,
    risk=Risk.LOW,
    toolset="compute",
    handler=lambda ctx, a: Done(id=a.thing_id),
)


class BigArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    size: int


class Blob(BaseModel):
    data: str


BIG = ToolSpec(
    name="big",
    title="Big",
    description="Big output.",
    input_model=BigArgs,
    output_model=Blob,
    risk=Risk.READ,
    toolset="compute",
    handler=lambda ctx, a: Blob(data="x" * a.size),
)

SLOW = ToolSpec(
    name="slow",
    title="Slow",
    description="Sleeps.",
    input_model=BigArgs,
    output_model=Blob,
    risk=Risk.READ,
    toolset="compute",
    handler=lambda ctx, a: (time.sleep(a.size), Blob(data=""))[1],
)


def _app(max_risk: str = "high", **extra: Any):  # type: ignore[no-untyped-def]
    conn = FakeConn()
    policy = {"read_only": max_risk == "read", "max_risk": max_risk}
    settings = make_settings(clouds=[{"name": "test", "policy": policy}], **extra)
    app = build_application(
        settings, connection_factory=lambda p, r: conn, specs=[DELETE, TAG, BIG, SLOW]
    )
    return app, conn


async def test_high_risk_requires_preview_then_token() -> None:
    app, conn = _app()
    first = await app.executor.call(DELETE, {"thing_id": "t1"})
    assert not first.is_error
    assert first.payload["status"] == "preview"
    assert conn.deleted == []
    token = first.payload["confirmation"]["token"]

    done = await app.executor.call(DELETE, {"thing_id": "t1", "confirmation_token": token})
    assert not done.is_error, done.payload
    assert done.payload["status"] == "completed"
    assert conn.deleted == ["t1"]

    replay = await app.executor.call(DELETE, {"thing_id": "t1", "confirmation_token": token})
    assert replay.is_error
    assert replay.payload["error"]["category"] == "confirmation_invalid"
    assert conn.deleted == ["t1"]


async def test_token_cannot_be_reused_for_other_target() -> None:
    app, conn = _app()
    token = (await app.executor.call(DELETE, {"thing_id": "t1"})).payload["confirmation"]["token"]
    other = await app.executor.call(DELETE, {"thing_id": "t2", "confirmation_token": token})
    assert other.is_error
    assert conn.deleted == []


async def test_dry_run_never_issues_token_or_executes() -> None:
    app, conn = _app()
    out = await app.executor.call(DELETE, {"thing_id": "t1", "dry_run": True})
    assert out.payload["status"] == "preview"
    assert "confirmation" not in out.payload
    low = await app.executor.call(TAG, {"thing_id": "t1", "dry_run": True})
    assert low.payload["status"] == "preview"
    assert conn.deleted == []


async def test_policy_hides_and_denies_writes() -> None:
    app, conn = _app(max_risk="read")
    assert set(app.catalog.specs) == {"big", "slow"}
    # Defence in depth: even a directly invoked spec is refused by the executor.
    out = await app.executor.call(DELETE, {"thing_id": "t1", "dry_run": True})
    assert out.is_error
    assert out.payload["error"]["category"] == "policy_denied"
    assert conn.deleted == []


async def test_medium_policy_hides_high() -> None:
    app, _ = _app(max_risk="medium")
    assert "delete_thing" not in app.catalog.specs
    assert "tag_thing" in app.catalog.specs


async def test_response_size_cap() -> None:
    app, _ = _app(limits={"max_response_bytes": 4096})
    out = await app.executor.call(BIG, {"size": 10_000})
    assert out.is_error
    assert out.payload["error"]["category"] == "response_too_large"


async def test_call_timeout() -> None:
    app, _ = _app(limits={"call_timeout_seconds": 0.2})
    out = await app.executor.call(SLOW, {"size": 1})
    assert out.is_error
    assert out.payload["error"]["category"] == "timeout"
    assert out.payload["error"]["retryable"] is True


async def test_audit_events(caplog: pytest.LogCaptureFixture) -> None:
    app, _ = _app()
    logger = logging.getLogger("openstack_mcp.audit")
    logger.propagate = True
    try:
        with caplog.at_level(logging.INFO, logger="openstack_mcp.audit"):
            first = await app.executor.call(DELETE, {"thing_id": "t1"})
            token = first.payload["confirmation"]["token"]
            await app.executor.call(DELETE, {"thing_id": "t1", "confirmation_token": token})
            await app.executor.call(BIG, {"size": 1})  # READ: not audited by default
    finally:
        logger.propagate = False
    events = [json.loads(r.getMessage()) for r in caplog.records if r.name == "openstack_mcp.audit"]
    assert [e["outcome"] for e in events] == ["previewed", "succeeded"]
    assert events[1]["targets"] == ["t1"]
    assert events[1]["scope"]["cloud"] == "test"
    assert token not in json.dumps(events)  # argument values are never logged


def test_spec_validation() -> None:
    with pytest.raises(ValueError, match="preview"):
        ToolSpec(
            name="x",
            title="x",
            description="x",
            input_model=DeleteArgs,
            output_model=Done,
            risk=Risk.HIGH,
            toolset="compute",
            handler=_delete,
        )
    with pytest.raises(ValueError, match="dry_run"):
        ToolSpec(
            name="x",
            title="x",
            description="x",
            input_model=BigArgs,
            output_model=Done,
            risk=Risk.MEDIUM,
            toolset="compute",
            handler=_delete,
        )
