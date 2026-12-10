"""Error mapping edges, log redaction of broken records, elicitation approval edges, catalog."""

from __future__ import annotations

import logging
from types import SimpleNamespace
from typing import Any

import mcp.types as types
import pytest
from keystoneauth1 import exceptions as ksa_exc
from mcp.shared.exceptions import NoBackChannelError
from openstack import exceptions as sdk_exc

from openstack_mcp.core.errors import ErrorCategory, ToolError, normalize_exception
from openstack_mcp.core.execution import Approval, ApprovalRequest
from openstack_mcp.core.scope import ExecutionScope
from openstack_mcp.mcp.server import ToolCatalog, _set_enum, approval_message, approver
from openstack_mcp.security.policy import Risk
from openstack_mcp.security.redaction import RedactingFilter
from tests.conftest import make_settings
from tests.unit.test_errors import _http
from tests.unit.test_executor import DELETE

pytestmark = pytest.mark.anyio

# --------------------------------------------------------------------------- error mapping


@pytest.mark.parametrize(
    ("status", "category"),
    [
        (405, ErrorCategory.UNSUPPORTED),
        (406, ErrorCategory.UNSUPPORTED),
        (501, ErrorCategory.UNSUPPORTED),
        (412, ErrorCategory.CONFLICT),
        (413, ErrorCategory.INVALID_ARGUMENT),
        (422, ErrorCategory.INVALID_ARGUMENT),
        (408, ErrorCategory.TIMEOUT),
        (502, ErrorCategory.UNAVAILABLE),
        (507, ErrorCategory.UNAVAILABLE),
        (418, ErrorCategory.INTERNAL),
    ],
)
def test_status_table(status: int, category: ErrorCategory) -> None:
    error = normalize_exception(_http(sdk_exc.HttpException, status, "something failed"))
    assert error.category == category
    assert error.to_dict()["status_code"] == status


def test_quota_words_only_count_for_quota_statuses() -> None:
    error = normalize_exception(_http(sdk_exc.HttpException, 500, "quota service crashed"))
    assert error.category == ErrorCategory.UNAVAILABLE


def test_keystoneauth_http_error_keeps_status_and_request_id() -> None:
    exc = ksa_exc.HttpError(message="Bad Gateway", http_status=502, request_id="req-9")
    error = normalize_exception(exc)
    assert (error.category, error.status_code) == (ErrorCategory.UNAVAILABLE, 502)
    assert error.to_dict()["request_id"] == "req-9"
    plain = ToolError(ErrorCategory.CONFLICT, "busy").to_dict()
    assert set(plain) == {"category", "message", "retryable"}


# --------------------------------------------------------------------------- log redaction


def test_broken_log_record_is_still_redacted() -> None:
    record = logging.LogRecord(
        "x", logging.INFO, __file__, 1, "password=hunter2 %s %s", ("only-one",), None
    )
    assert RedactingFilter().filter(record) is True
    assert "hunter2" not in record.getMessage()
    assert record.args is None


# --------------------------------------------------------------------------- approvals

REQUEST = ApprovalRequest(
    tool="execute_service_operation",
    title="Delete server",
    risk=Risk.HIGH,
    scope=ExecutionScope("test", None, None),
    arguments={"note": "x" * 700},
    token="tok",
)


def test_approval_message_truncates_arguments_and_names_defaults() -> None:
    message = approval_message(REQUEST)
    assert "project: (the profile default)" in message
    assert "region: (default)" in message
    arguments = message.split("Arguments: ", 1)[1]
    assert len(arguments) == 601
    assert arguments.endswith("…")


def context(elicit: Any, *, form: bool = True, url: bool = False) -> Any:
    elicitation = SimpleNamespace(form=object() if form else None, url=object() if url else None)
    session = SimpleNamespace(
        client_capabilities=SimpleNamespace(elicitation=elicitation), elicit_form=elicit
    )
    return SimpleNamespace(session=session, protocol_version="2025-06-18", request_id=7)


PARAMS = SimpleNamespace(input_responses=None)


def answering(result: Any) -> Any:
    async def elicit(message: str, schema: Any, related_request_id: Any) -> Any:
        if isinstance(result, BaseException):
            raise result
        return result

    return elicit


@pytest.mark.parametrize(
    ("result", "expected"),
    [
        (types.ElicitResult(action="accept", content={"approve": True}), Approval.APPROVED),
        (types.ElicitResult(action="accept", content={"approve": False}), Approval.DECLINED),
        (types.ElicitResult(action="accept", content={"approve": "yes"}), Approval.DECLINED),
        (types.ElicitResult(action="decline"), Approval.DECLINED),
        (types.ElicitResult(action="decline", content={"approve": True}), Approval.DECLINED),
        (types.ElicitResult(action="cancel"), Approval.DECLINED),
        (NoBackChannelError("elicitation/create"), Approval.UNAVAILABLE),
    ],
)
async def test_elicitation_answers(result: Any, expected: Approval) -> None:
    approve = approver(context(answering(result)), PARAMS)  # type: ignore[arg-type]
    assert await approve(REQUEST) is expected


async def test_url_only_elicitation_cannot_ask() -> None:
    asked: list[str] = []

    async def elicit(message: str, schema: Any, related_request_id: Any) -> Any:
        asked.append(message)

    approve = approver(context(elicit, form=False, url=True), PARAMS)  # type: ignore[arg-type]
    assert await approve(REQUEST) is Approval.UNAVAILABLE
    assert not asked


# --------------------------------------------------------------------------- catalog and schemas


def test_duplicate_tool_names_are_refused() -> None:
    with pytest.raises(ValueError, match="duplicate tool names"):
        ToolCatalog([DELETE, DELETE], make_settings(), int(Risk.HIGH))


def test_set_enum_handles_plain_and_missing_properties() -> None:
    schema: dict[str, Any] = {"properties": {"cloud": {"type": "string"}}}
    _set_enum(schema, "cloud", ["a", "b"])
    _set_enum(schema, "region", ["r"])
    assert schema == {"properties": {"cloud": {"type": "string", "enum": ["a", "b"]}}}
