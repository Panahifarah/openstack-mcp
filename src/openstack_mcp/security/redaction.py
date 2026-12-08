"""Logging setup: stderr only, SDK loggers capped, credentials redacted."""

from __future__ import annotations

import logging
import sys

from openstack_mcp.core.errors import sanitize

# Loggers of libraries that can log request headers or bodies at DEBUG.
NOISY_LOGGERS = ("openstack", "keystoneauth", "keystoneauth1", "urllib3", "stevedore", "requests")


class RedactingFilter(logging.Filter):
    """Redacts tokens, secrets and URLs from every record that passes through a handler."""

    def filter(self, record: logging.LogRecord) -> bool:
        try:
            message = record.getMessage()
        except Exception:  # noqa: BLE001 - a broken record must not break logging
            message = str(record.msg)
        record.msg = sanitize(message, limit=4000)
        record.args = None
        return True


def configure_logging(level: str) -> None:
    """Send application logs to stderr. Stdout is reserved for the stdio MCP transport."""
    root = logging.getLogger()
    for handler in list(root.handlers):
        root.removeHandler(handler)
    handler = logging.StreamHandler(sys.stderr)
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    handler.addFilter(RedactingFilter())
    root.addHandler(handler)
    root.setLevel(level)
    for name in NOISY_LOGGERS:
        # Never below WARNING: keystoneauth logs request headers at DEBUG.
        logging.getLogger(name).setLevel(
            max(logging.WARNING, logging.getLevelNamesMapping()[level])
        )
