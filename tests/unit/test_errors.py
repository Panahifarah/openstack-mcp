from typing import Any

import pytest
import requests
from keystoneauth1 import exceptions as ksa_exc
from openstack import exceptions as sdk_exc

from openstack_mcp.core.errors import ErrorCategory, ToolError, normalize_exception, sanitize


def _http(cls: type[sdk_exc.HttpException], status: int, details: str) -> Any:
    response = requests.Response()
    response.status_code = status
    response.headers["x-openstack-request-id"] = "req-123"
    return cls(message="Error", response=response, details=details)


@pytest.mark.parametrize(
    ("status", "details", "category", "retryable"),
    [
        (400, "Invalid flavorRef", ErrorCategory.INVALID_ARGUMENT, False),
        (
            401,
            "The request you have made requires authentication.",
            ErrorCategory.UNAUTHENTICATED,
            False,
        ),
        (403, "Policy doesn't allow os_compute_api:servers:create", ErrorCategory.FORBIDDEN, False),
        (
            403,
            "Quota exceeded for cores: Requested 4, but already used 20 of 20",
            ErrorCategory.QUOTA_EXCEEDED,
            False,
        ),
        (
            409,
            "Quota exceeded for resources: ['port']. OverQuota",
            ErrorCategory.QUOTA_EXCEEDED,
            False,
        ),
        (409, "Instance is in task_state deleting", ErrorCategory.CONFLICT, False),
        (413, "Maximum number of ports exceeded (quota)", ErrorCategory.QUOTA_EXCEEDED, False),
        (404, "Server not found", ErrorCategory.NOT_FOUND, False),
        (429, "Rate limit", ErrorCategory.RATE_LIMITED, True),
        (503, "Service Unavailable", ErrorCategory.UNAVAILABLE, True),
        (504, "Gateway Timeout", ErrorCategory.TIMEOUT, True),
    ],
)
def test_http_mapping(status: int, details: str, category: ErrorCategory, retryable: bool) -> None:
    err = normalize_exception(_http(sdk_exc.HttpException, status, details))
    assert err.category == category
    assert err.retryable is retryable
    assert err.status_code == status
    assert err.request_id == "req-123"
    assert details.split()[0] in err.message


def test_keystoneauth_errors() -> None:
    assert normalize_exception(ksa_exc.ConnectFailure("x")).category == ErrorCategory.UNAVAILABLE
    assert normalize_exception(ksa_exc.ConnectTimeout("x")).category == ErrorCategory.TIMEOUT
    assert normalize_exception(ksa_exc.SSLError("x")).category == ErrorCategory.UNAVAILABLE
    assert normalize_exception(ksa_exc.EndpointNotFound("x")).category == ErrorCategory.UNSUPPORTED
    missing = ksa_exc.MissingRequiredOptions([])
    assert normalize_exception(missing).category == ErrorCategory.NOT_CONFIGURED


def test_unexpected_errors_hide_details() -> None:
    err = normalize_exception(RuntimeError("password=hunter2 at /etc/secret"))
    assert err.category == ErrorCategory.INTERNAL
    assert "hunter2" not in err.message


def test_tool_error_passthrough() -> None:
    original = ToolError(ErrorCategory.POLICY_DENIED, "no")
    assert normalize_exception(original) is original


def test_sanitize_removes_urls_and_tokens() -> None:
    text = (
        "Error for url: https://nova.internal:8774/v2.1/servers "
        "X-Auth-Token: gAAAAABlongtokenvalue1234567890 "
        'password="hunter2" secret: abc application_credential_secret=xyz '
        "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxIn0.abcdefghij"
    )
    out = sanitize(text)
    for leaked in ("nova.internal", "gAAAAAB", "hunter2", "abc", "xyz", "eyJhbGci"):
        assert leaked not in out
    assert "[url]" in out


def test_sanitize_caps_length() -> None:
    assert len(sanitize("x" * 5000)) == 500


def test_service_missing_from_catalog_is_unsupported_not_credentials() -> None:
    """Regression: ServiceDisabledException subclasses ConfigException and was reported as
    missing credentials."""
    err = normalize_exception(
        sdk_exc.ServiceDisabledException("Service 'dns' is disabled: not in the catalog")
    )
    assert err.category is ErrorCategory.UNSUPPORTED
    assert "catalog" in err.message
    assert "credentials" not in err.message


def test_non_json_response_is_unavailable_not_internal() -> None:
    import requests

    response = requests.Response()
    response._content = b"<html>proxy error</html>"
    try:
        response.json()
    except requests.exceptions.JSONDecodeError as exc:
        error = normalize_exception(exc)
    assert error.category == ErrorCategory.UNAVAILABLE
    assert "not valid JSON" in error.message
