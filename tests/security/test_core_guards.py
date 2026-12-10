"""Connection reuse and project verification, named-cloud isolation, policy engine, audit output."""

from __future__ import annotations

import json
import logging
import sys
from pathlib import Path
from typing import Any

import pytest

from openstack_mcp.config.settings import CloudProfile
from openstack_mcp.core.connection import (
    ConnectionManager,
    ScopedConnection,
    default_connection_factory,
)
from openstack_mcp.core.errors import ErrorCategory, ToolError
from openstack_mcp.core.scope import ExecutionScope
from openstack_mcp.security.audit import AUDIT_LOGGER, AuditLog, configure_audit
from openstack_mcp.security.policy import PolicyEngine, Risk
from tests.conftest import make_settings

PROJECT = "a" * 32
OTHER = "b" * 32


class Conn:
    """Stands in for an openstacksdk Connection."""

    def __init__(self, project: str = PROJECT, fail_close: bool = False) -> None:
        self.current_project_id = project
        self.closed = 0
        self.fail_close = fail_close
        self.scoped: dict[str, Conn] = {}

    def connect_as(self, **kwargs: Any) -> Conn:
        project = kwargs["project_id"]
        return self.scoped.setdefault(project, Conn(project))

    def close(self) -> None:
        self.closed += 1
        if self.fail_close:
            raise RuntimeError("socket already gone")


# --------------------------------------------------------------------------- project check


def test_token_of_another_project_is_refused() -> None:
    scoped = ScopedConnection(conn=Conn(OTHER), semaphore=None)  # type: ignore[arg-type]
    with pytest.raises(ToolError) as info:
        scoped.verify(ExecutionScope("c", None, PROJECT))
    assert info.value.category == ErrorCategory.SCOPE_DENIED
    assert scoped.project_id is None  # not cached: every later call is checked again


def test_verified_project_is_cached() -> None:
    conn = Conn(PROJECT)
    scoped = ScopedConnection(conn=conn, semaphore=None)  # type: ignore[arg-type]
    assert scoped.verify(ExecutionScope("c", None, PROJECT)) == PROJECT
    conn.current_project_id = OTHER
    assert scoped.verify(ExecutionScope("c", None, PROJECT)) == PROJECT


def test_own_project_scope_takes_the_token_project() -> None:
    scoped = ScopedConnection(conn=Conn(OTHER), semaphore=None)  # type: ignore[arg-type]
    assert scoped.verify(ExecutionScope("c", None, None)) == OTHER


# --------------------------------------------------------------------------- connection manager


def manager(conns: list[Conn]) -> tuple[ConnectionManager, list[tuple[str, str | None]]]:
    calls: list[tuple[str, str | None]] = []
    pending = iter(conns)

    def factory(profile: CloudProfile, region: str | None) -> Conn:
        calls.append((profile.name, region))
        return next(pending)

    return ConnectionManager(make_settings(), factory), calls


def test_projects_share_one_base_connection_per_region() -> None:
    base, other_region = Conn(), Conn()
    mgr, calls = manager([base, other_region])
    own = mgr.get(ExecutionScope("test", None, None))
    assert own.conn is base
    assert mgr.get(ExecutionScope("test", None, None)) is own
    rescoped = mgr.get(ExecutionScope("test", None, OTHER))
    assert rescoped.conn is base.scoped[OTHER]
    assert rescoped is not own
    mgr.get(ExecutionScope("test", "R2", None))
    assert calls == [("test", None), ("test", "R2")]


def test_close_all_closes_each_connection_once_and_survives_errors() -> None:
    base = Conn(fail_close=True)
    mgr, _ = manager([base])
    mgr.get(ExecutionScope("test", None, None))
    mgr.get(ExecutionScope("test", None, OTHER))
    mgr.close_all()
    assert base.closed == 1  # base and the own-project scope are the same object
    assert base.scoped[OTHER].closed == 1
    # Cleared: the next call builds a new connection.
    with pytest.raises(StopIteration):
        mgr.get(ExecutionScope("test", None, None))


# --------------------------------------------------------------------------- named clouds

CLOUDS = """
clouds:
  good:
    region_name: R1
    interface: internal
    auth: {auth_url: "https://keystone.example.com/v3", username: yaml-user,
           project_id: %(p)s, user_domain_id: default}
""".replace("%(p)s", PROJECT)
SECURE = """
clouds:
  good:
    auth: {password: from-secure-file}
"""


@pytest.fixture
def named(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (tmp_path / "clouds.yaml").write_text(CLOUDS)
    (tmp_path / "secure.yaml").write_text(SECURE)
    monkeypatch.setenv("OS_CLIENT_CONFIG_FILE", str(tmp_path / "clouds.yaml"))
    monkeypatch.setenv("OS_CLIENT_SECURE_FILE", str(tmp_path / "secure.yaml"))
    monkeypatch.delenv("OS_CLOUD", raising=False)
    # Credentials in the environment must not leak into a named cloud.
    monkeypatch.setenv("OS_AUTH_URL", "https://attacker.example.net/v3")
    monkeypatch.setenv("OS_USERNAME", "env-user")
    monkeypatch.setenv("OS_PASSWORD", "env-password")


@pytest.mark.usefixtures("named")
def test_named_cloud_ignores_os_environment_credentials() -> None:
    # openstacksdk 4.26 keeps OS_* variables in a separate "envvars" cloud, so this holds even
    # without the factory's load_envvars=False; the test guards the result, not that switch.
    conn = default_connection_factory(CloudProfile(name="x", os_cloud="good"), None)
    auth = conn.config.config["auth"]
    assert auth["auth_url"] == "https://keystone.example.com/v3"
    assert auth["username"] == "yaml-user"
    assert auth["password"] == "from-secure-file"


@pytest.mark.usefixtures("named")
def test_profile_interface_overrides_clouds_yaml() -> None:
    conn = default_connection_factory(CloudProfile(name="x", os_cloud="good"), None)
    assert conn.config.config["interface"] == "internal"
    profile = CloudProfile(name="x", os_cloud="good", interface="public")
    conn = default_connection_factory(profile, None)
    assert conn.config.config["interface"] == "public"


# --------------------------------------------------------------------------- policy


def test_risk_parse() -> None:
    assert Risk.parse(Risk.LOW) is Risk.LOW
    assert Risk.parse(2) is Risk.MEDIUM
    assert Risk.parse(" High ") is Risk.HIGH
    with pytest.raises(ValueError, match="unknown risk level"):
        Risk.parse("critical")
    with pytest.raises(ValueError, match="is not a valid Risk"):
        Risk.parse(7)


def engine() -> PolicyEngine:
    settings = make_settings(
        clouds=[
            {"name": "ro", "policy": {"read_only": True}},
            {"name": "ops", "policy": {"read_only": False, "max_risk": "medium"}},
        ]
    )
    return PolicyEngine(settings.profiles)


def test_registration_follows_the_most_permissive_profile() -> None:
    policy = engine()
    assert policy.max_risk() is Risk.MEDIUM
    assert policy.is_registrable(Risk.MEDIUM)
    assert not policy.is_registrable(Risk.HIGH)


def test_each_call_is_held_to_its_own_profile() -> None:
    policy = engine()
    policy.authorize(Risk.MEDIUM, "ops")
    with pytest.raises(ToolError) as info:
        policy.authorize(Risk.LOW, "ro")
    assert info.value.category == ErrorCategory.POLICY_DENIED
    with pytest.raises(ToolError) as info:
        policy.authorize(Risk.READ, "nope")
    assert info.value.category == ErrorCategory.SCOPE_DENIED


# --------------------------------------------------------------------------- audit


@pytest.fixture
def audit_logger() -> Any:
    logger = logging.getLogger(AUDIT_LOGGER)
    saved = (list(logger.handlers), logger.level, logger.propagate)
    yield logger
    for handler in list(logger.handlers):
        logger.removeHandler(handler)
        handler.close()
    logger.handlers, logger.level, logger.propagate = saved[0], saved[1], saved[2]


def test_audit_file_gets_one_json_line_per_event(audit_logger: Any, tmp_path: Path) -> None:
    path = tmp_path / "audit.log"
    configure_audit(path)
    configure_audit(path)  # reconfiguring replaces the handler instead of adding a second
    assert len(audit_logger.handlers) == 1
    assert audit_logger.propagate is False
    log = AuditLog(audit_reads=False)
    scope = ExecutionScope("test", "R1", PROJECT)
    log.record(tool="list_servers", risk=Risk.READ, scope=scope, outcome="ok", argument_names=[])
    log.record(
        tool="execute_service_operation",
        risk=Risk.HIGH,
        scope=scope,
        outcome="error",
        argument_names=["params", "operation"],
        targets=["t1"],
        category="conflict",
        request_id="req-1",
        duration_ms=0,
        operation="compute.server.delete",
    )
    lines = path.read_text().splitlines()
    assert len(lines) == 1  # the read was not audited
    event = json.loads(lines[0])
    assert event["arguments"] == ["operation", "params"]
    assert event["scope"] == {"cloud": "test", "region": "R1", "project_id": PROJECT}
    assert (event["request_id"], event["duration_ms"], event["category"]) == (
        "req-1",
        0,
        "conflict",
    )
    assert event["operation"] == "compute.server.delete"


def test_audit_defaults_to_stderr(audit_logger: Any) -> None:
    configure_audit(None)
    (handler,) = audit_logger.handlers
    assert isinstance(handler, logging.StreamHandler)
    assert handler.stream is sys.stderr  # stdout carries the stdio MCP transport


def test_reads_are_audited_when_asked(audit_logger: Any, tmp_path: Path) -> None:
    path = tmp_path / "audit.log"
    configure_audit(path)
    AuditLog(audit_reads=True).record(
        tool="list_servers", risk=Risk.READ, scope=None, outcome="ok", argument_names=[]
    )
    event = json.loads(path.read_text())
    assert event["tool"] == "list_servers"
    assert "scope" not in event
