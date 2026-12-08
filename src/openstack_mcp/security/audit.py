"""Structured audit events for state-changing calls."""

from __future__ import annotations

import json
import logging
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from openstack_mcp.core.scope import ExecutionScope
from openstack_mcp.security.policy import Risk

AUDIT_LOGGER = "openstack_mcp.audit"


def configure_audit(audit_file: Path | None) -> logging.Logger:
    """Audit logging is always on at INFO, independent of the application log level."""
    logger = logging.getLogger(AUDIT_LOGGER)
    logger.setLevel(logging.INFO)
    logger.propagate = False
    for old in list(logger.handlers):
        logger.removeHandler(old)
    handler: logging.Handler
    if audit_file is not None:
        handler = logging.FileHandler(audit_file, encoding="utf-8")
    else:
        handler = logging.StreamHandler(sys.stderr)
    handler.setFormatter(logging.Formatter("%(message)s"))
    logger.addHandler(handler)
    return logger


class AuditLog:
    def __init__(self, audit_reads: bool, logger: logging.Logger | None = None) -> None:
        self._audit_reads = audit_reads
        self._logger = logger or logging.getLogger(AUDIT_LOGGER)

    def record(
        self,
        *,
        tool: str,
        risk: Risk,
        scope: ExecutionScope | None,
        outcome: str,
        argument_names: list[str],
        targets: list[str] | None = None,
        category: str | None = None,
        request_id: str | None = None,
        duration_ms: int | None = None,
        operation: str | None = None,
    ) -> None:
        if risk == Risk.READ and not self._audit_reads:
            return
        event: dict[str, Any] = {
            "ts": datetime.now(UTC).isoformat(timespec="milliseconds"),
            "event": "openstack_mcp.call",
            "tool": tool,
            "risk": risk.label,
            "outcome": outcome,
            "arguments": sorted(argument_names),
        }
        if operation:
            event["operation"] = operation
        if scope is not None:
            event["scope"] = {
                "cloud": scope.cloud,
                "region": scope.region,
                "project_id": scope.project_id,
            }
        if targets:
            event["targets"] = targets
        if category:
            event["category"] = category
        if request_id:
            event["request_id"] = request_id
        if duration_ms is not None:
            event["duration_ms"] = duration_ms
        self._logger.info(json.dumps(event, sort_keys=True))
