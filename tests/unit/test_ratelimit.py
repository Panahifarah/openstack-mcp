"""Call and write limits: refuse before OpenStack, before asking the human, before the token."""

from __future__ import annotations

from typing import Any

import pytest

from openstack_mcp.app import build_application
from openstack_mcp.core.errors import ErrorCategory, ToolError
from openstack_mcp.core.execution import Approval, ApprovalRequest
from openstack_mcp.core.ratelimit import RateLimiter
from tests.conftest import FakeCloud, make_settings
from tests.unit.test_service_tools import CINDER, VOL, history, versions, volume

pytestmark = pytest.mark.anyio


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


def test_window_refuses_then_recovers() -> None:
    clock = Clock()
    rl = RateLimiter(clock)
    for _ in range(3):
        rl.acquire("k", 3, "calls")
    with pytest.raises(ToolError) as info:
        rl.acquire("k", 3, "calls")
    assert info.value.category == ErrorCategory.RATE_LIMITED
    assert info.value.retryable
    assert info.value.details["retry_after_seconds"] == 60
    clock.now += 30
    with pytest.raises(ToolError) as info:
        rl.check("k", 3, "calls")
    assert info.value.details["retry_after_seconds"] == 30
    clock.now += 30
    rl.acquire("k", 3, "calls")  # the first three left the window


def test_check_records_nothing_and_zero_disables() -> None:
    rl = RateLimiter(Clock())
    for _ in range(10):
        rl.check("k", 1, "calls")
        rl.acquire("off", 0, "calls")
    rl.acquire("k", 1, "calls")
    rl.acquire("other", 1, "calls")  # keys are independent


def app(cloud: FakeCloud, **limits: Any) -> Any:
    policy = {"read_only": False, "max_risk": "high"}
    settings = make_settings(clouds=[{"name": "test", "policy": policy}], limits=limits)
    versions(cloud)
    cloud.mocker.get(f"{CINDER}/volumes/{VOL}", json={"volume": volume()})
    cloud.mocker.get(f"{CINDER}/snapshots/detail", json={"snapshots": []})
    cloud.mocker.delete(f"{CINDER}/volumes/{VOL}", status_code=202)
    return build_application(settings, connection_factory=cloud.connection_factory)


class Recorder:
    def __init__(self) -> None:
        self.asked = 0

    async def __call__(self, req: ApprovalRequest) -> Approval:
        self.asked += 1
        return Approval.APPROVED


async def delete(application: Any, approver: Recorder) -> tuple[str, Any]:
    spec = application.catalog.specs["delete_volume"]
    first = await application.executor.call(spec, {"volume_id": VOL})
    assert first.payload["status"] == "preview", first.payload
    token = first.payload["confirmation"]["token"]
    args = {"volume_id": VOL, "confirmation_token": token}
    return token, await application.executor.call(spec, args, approver)


async def test_write_limit_refuses_before_approval_and_keeps_the_token(
    fake_cloud: FakeCloud,
) -> None:
    application = app(fake_cloud, max_writes_per_minute=1)
    human = Recorder()
    _, done = await delete(application, human)
    assert not done.is_error, done.payload
    token, refused = await delete(application, human)  # the preview itself is not limited
    assert refused.payload["error"]["category"] == "rate_limited"
    assert refused.payload["error"]["retryable"] is True
    assert human.asked == 1  # not asked again
    assert len(history(fake_cloud, "DELETE", "/volumes/")) == 1
    # The refused call did not spend its token: it works once the window has room.
    application.executor.rate = RateLimiter()
    spec = application.catalog.specs["delete_volume"]
    later = await application.executor.call(
        spec, {"volume_id": VOL, "confirmation_token": token}, human
    )
    assert not later.is_error, later.payload


async def test_previews_and_dry_runs_are_not_writes(fake_cloud: FakeCloud) -> None:
    application = app(fake_cloud, max_writes_per_minute=1)
    spec = application.catalog.specs["delete_volume"]
    for _ in range(3):
        out = await application.executor.call(spec, {"volume_id": VOL})
        assert out.payload["status"] == "preview"
    _, done = await delete(application, Recorder())
    assert not done.is_error, done.payload


async def test_call_limit_covers_every_tool(fake_cloud: FakeCloud) -> None:
    application = app(fake_cloud, max_calls_per_minute=2, max_writes_per_minute=0)
    spec = application.catalog.specs["list_clouds"]
    assert not (await application.executor.call(spec, {})).is_error
    assert not (await application.executor.call(spec, {})).is_error
    third = await application.executor.call(spec, {})
    assert third.payload["error"]["category"] == "rate_limited"
    assert third.payload["error"]["details"]["retry_after_seconds"] >= 1


async def test_write_limits_are_per_cloud_and_spare_reads(fake_cloud: FakeCloud) -> None:
    application = app(fake_cloud, max_writes_per_minute=1)
    await delete(application, Recorder())
    reads = application.catalog.specs["list_clouds"]
    assert not (await application.executor.call(reads, {})).is_error
    application.executor.rate.acquire(("writes", "elsewhere"), 1, "write calls")
