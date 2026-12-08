import logging
import subprocess
import sys

import pytest

from openstack_mcp.security.redaction import RedactingFilter, configure_logging


def test_filter_redacts() -> None:
    record = logging.LogRecord(
        "openstack",
        logging.WARNING,
        __file__,
        1,
        "REQ: curl -H 'X-Auth-Token: %s' https://nova.internal/v2.1 password=%s",
        ("gAAAAABsecrettokenvalue123456789", "hunter2"),
        None,
    )
    assert RedactingFilter().filter(record)
    message = record.getMessage()
    assert "gAAAAAB" not in message
    assert "hunter2" not in message
    assert "nova.internal" not in message


def test_sdk_loggers_never_debug() -> None:
    configure_logging("DEBUG")
    for name in ("keystoneauth", "openstack", "urllib3"):
        assert logging.getLogger(name).getEffectiveLevel() >= logging.WARNING


@pytest.mark.parametrize("args", [["--check-config"], ["--version"]])
def test_cli_keeps_stdout_clean_on_config_check(args: list[str]) -> None:
    proc = subprocess.run(  # noqa: S603 - fixed arguments
        [sys.executable, "-m", "openstack_mcp", *args],
        capture_output=True,
        text=True,
        env={"OS_CLOUD": "test", "PATH": ""},
        timeout=60,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    if args == ["--check-config"]:
        assert proc.stdout == ""
        assert "configuration ok" in proc.stderr


def test_cli_reports_config_errors_without_values() -> None:
    proc = subprocess.run(
        [sys.executable, "-m", "openstack_mcp", "--check-config"],
        capture_output=True,
        text=True,
        env={"OPENSTACK_MCP_PROJECT_IDS": "leaky-value", "PATH": ""},
        timeout=60,
        check=False,
    )
    assert proc.returncode == 2
    assert "leaky-value" not in proc.stderr
    assert proc.stdout == ""
