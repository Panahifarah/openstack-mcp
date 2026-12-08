import pytest

from openstack_mcp.core.errors import ErrorCategory, ToolError
from openstack_mcp.core.scope import ExecutionScope
from openstack_mcp.security.confirmation import ConfirmationManager

SCOPE = ExecutionScope("prod", "R1", "a" * 32)
ARGS = {"server_id": "s1", "dry_run": False}


class Clock:
    def __init__(self) -> None:
        self.now = 1_000_000.0

    def __call__(self) -> float:
        return self.now


def _invalid(fn) -> None:  # type: ignore[no-untyped-def]
    with pytest.raises(ToolError) as info:
        fn()
    assert info.value.category == ErrorCategory.CONFIRMATION_INVALID


def test_round_trip_and_single_use() -> None:
    m = ConfirmationManager(300)
    token = m.issue("delete_server", ARGS, SCOPE)
    m.verify(token, "delete_server", {**ARGS, "confirmation_token": token}, SCOPE)
    _invalid(lambda: m.verify(token, "delete_server", ARGS, SCOPE))


def test_bound_to_tool_args_and_scope() -> None:
    m = ConfirmationManager(300)
    token = m.issue("delete_server", ARGS, SCOPE)
    _invalid(lambda: m.verify(token, "delete_volume", ARGS, SCOPE))
    _invalid(lambda: m.verify(token, "delete_server", {**ARGS, "server_id": "s2"}, SCOPE))
    other = ExecutionScope("prod", "R1", "b" * 32)
    _invalid(lambda: m.verify(token, "delete_server", ARGS, other))


def test_expiry() -> None:
    clock = Clock()
    m = ConfirmationManager(300, clock=clock)
    token = m.issue("delete_server", ARGS, SCOPE)
    clock.now += 301
    _invalid(lambda: m.verify(token, "delete_server", ARGS, SCOPE))


def test_garbage_and_tampering() -> None:
    m = ConfirmationManager(300)
    token = m.issue("delete_server", ARGS, SCOPE)
    _invalid(lambda: m.verify("garbage", "delete_server", ARGS, SCOPE))
    _invalid(lambda: m.verify(token[:-2] + "AA", "delete_server", ARGS, SCOPE))


def test_tokens_do_not_survive_restart() -> None:
    token = ConfirmationManager(300).issue("delete_server", ARGS, SCOPE)
    _invalid(lambda: ConfirmationManager(300).verify(token, "delete_server", ARGS, SCOPE))
