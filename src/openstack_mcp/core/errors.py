"""Error categories and normalization of OpenStack and SDK exceptions.

Every failure that reaches a client is a :class:`ToolError` with a closed category, a
``retryable`` flag and a sanitized message. OpenStack fault text is kept (agents need it to
correct their arguments) but URLs, tokens and overly long bodies are removed.
"""

from __future__ import annotations

import re
from enum import StrEnum
from typing import Any

from keystoneauth1 import exceptions as ksa_exc
from openstack import exceptions as sdk_exc
from requests import exceptions as requests_exc

MAX_DETAIL_CHARS = 500


class ErrorCategory(StrEnum):
    INVALID_ARGUMENT = "invalid_argument"
    NOT_FOUND = "not_found"
    FORBIDDEN = "forbidden"
    UNAUTHENTICATED = "unauthenticated"
    QUOTA_EXCEEDED = "quota_exceeded"
    CONFLICT = "conflict"
    RATE_LIMITED = "rate_limited"
    UNAVAILABLE = "unavailable"
    TIMEOUT = "timeout"
    UNSUPPORTED = "unsupported"
    NOT_CONFIGURED = "not_configured"
    POLICY_DENIED = "policy_denied"
    SCOPE_DENIED = "scope_denied"
    CONFIRMATION_INVALID = "confirmation_invalid"
    CONFIRMATION_DECLINED = "confirmation_declined"
    RESPONSE_TOO_LARGE = "response_too_large"
    INTERNAL = "internal"


RETRYABLE = frozenset(
    {ErrorCategory.RATE_LIMITED, ErrorCategory.UNAVAILABLE, ErrorCategory.TIMEOUT}
)


class ToolError(Exception):
    """A failure reported to the MCP client as an ``isError`` tool result."""

    def __init__(
        self,
        category: ErrorCategory,
        message: str,
        *,
        request_id: str | None = None,
        status_code: int | None = None,
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.category = category
        self.message = message
        self.request_id = request_id
        self.status_code = status_code
        self.details = details or {}

    @property
    def retryable(self) -> bool:
        return self.category in RETRYABLE

    def to_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {
            "category": self.category.value,
            "message": self.message,
            "retryable": self.retryable,
        }
        if self.status_code is not None:
            data["status_code"] = self.status_code
        if self.request_id:
            data["request_id"] = self.request_id
        if self.details:
            data["details"] = self.details
        return data


_URL_RE = re.compile(r"\b[a-zA-Z][a-zA-Z0-9+.-]*://[^\s'\"<>]+")
_TOKEN_HEADER_RE = re.compile(r"(?i)(x-(?:auth|subject)-token|authorization)\s*[:=]\s*\S+")
# Fernet tokens start with gAAAA; JWS tokens have three base64url segments.
_FERNET_RE = re.compile(r"gAAAAA[A-Za-z0-9_\-=]{20,}")
_JWT_RE = re.compile(r"\beyJ[A-Za-z0-9_\-]+\.[A-Za-z0-9_\-]+\.[A-Za-z0-9_\-]+")
_SECRET_KV_RE = re.compile(
    r"(?i)\b(password|passwd|secret|application_credential_secret|token)\b"
    r"(['\"]?\s*[:=]\s*)(['\"]?)[^\s'\",}]+"
)


def sanitize(text: str, limit: int = MAX_DETAIL_CHARS) -> str:
    """Remove URLs and credential-like values from text, collapse whitespace, cap length."""
    text = _TOKEN_HEADER_RE.sub(r"\1: [redacted]", text)
    text = _SECRET_KV_RE.sub(r"\1\2\3[redacted]", text)
    text = _FERNET_RE.sub("[redacted-token]", text)
    text = _JWT_RE.sub("[redacted-token]", text)
    text = _URL_RE.sub("[url]", text)
    text = " ".join(text.split())
    if len(text) > limit:
        text = text[: limit - 1] + "…"
    return text


def _http_message(exc: sdk_exc.HttpException) -> str:
    details = getattr(exc, "details", None)
    message = getattr(exc, "message", None)
    parts = [p for p in (message, details) if p and p != "Error"]
    return sanitize(" ".join(str(p) for p in parts) or type(exc).__name__)


def _looks_like_quota(status: int | None, text: str) -> bool:
    lowered = text.lower()
    if "quota" in lowered or "overquota" in lowered or "over limit" in lowered:
        return status in (403, 409, 413, None)
    return False


def _category_for_status(status: int | None, text: str) -> ErrorCategory:
    if _looks_like_quota(status, text):
        return ErrorCategory.QUOTA_EXCEEDED
    match status:
        case 400 | 422:
            return ErrorCategory.INVALID_ARGUMENT
        case 401:
            return ErrorCategory.UNAUTHENTICATED
        case 403:
            return ErrorCategory.FORBIDDEN
        case 404:
            return ErrorCategory.NOT_FOUND
        case 405 | 406 | 501:
            return ErrorCategory.UNSUPPORTED
        case 409 | 412:
            return ErrorCategory.CONFLICT
        case 413:
            return ErrorCategory.INVALID_ARGUMENT
        case 429:
            return ErrorCategory.RATE_LIMITED
        case 408 | 504:
            return ErrorCategory.TIMEOUT
        case 502 | 503:
            return ErrorCategory.UNAVAILABLE
    if status is not None and status >= 500:
        return ErrorCategory.UNAVAILABLE
    return ErrorCategory.INTERNAL


def normalize_exception(exc: BaseException) -> ToolError:
    """Map any exception raised while serving a tool call to a :class:`ToolError`."""
    if isinstance(exc, ToolError):
        return exc

    if isinstance(exc, sdk_exc.HttpException):
        status = getattr(exc, "status_code", None)
        text = _http_message(exc)
        return ToolError(
            _category_for_status(status, text),
            text,
            request_id=getattr(exc, "request_id", None),
            status_code=status,
        )

    if isinstance(exc, ksa_exc.HttpError):
        status = getattr(exc, "http_status", None)
        text = sanitize(getattr(exc, "message", None) or type(exc).__name__)
        return ToolError(
            _category_for_status(status, text),
            text,
            request_id=getattr(exc, "request_id", None),
            status_code=status,
        )

    simple: list[
        tuple[type[BaseException] | tuple[type[BaseException], ...], ErrorCategory, str]
    ] = [
        (sdk_exc.ResourceTimeout, ErrorCategory.TIMEOUT, "Timed out waiting for the resource."),
        (
            (ksa_exc.ConnectTimeout, TimeoutError),
            ErrorCategory.TIMEOUT,
            "Timed out connecting to the OpenStack endpoint.",
        ),
        (
            # Raised only by Response.json(): the service answered, but not with JSON.
            requests_exc.JSONDecodeError,
            ErrorCategory.UNAVAILABLE,
            "The OpenStack service returned a response that is not valid JSON.",
        ),
        (
            ksa_exc.SSLError,
            ErrorCategory.UNAVAILABLE,
            "TLS verification failed for the OpenStack endpoint. Check the CA configuration.",
        ),
        (
            (ksa_exc.ConnectFailure, ksa_exc.UnknownConnectionError),
            ErrorCategory.UNAVAILABLE,
            "Could not connect to the OpenStack endpoint.",
        ),
        (
            (ksa_exc.EndpointNotFound, sdk_exc.EndpointNotFound, ksa_exc.EmptyCatalog),
            ErrorCategory.UNSUPPORTED,
            "The service is not in this cloud's catalog for the selected region and interface.",
        ),
        (
            # A ConfigException subclass: must come before the credentials rule below.
            sdk_exc.ServiceDisabledException,
            ErrorCategory.UNSUPPORTED,
            "The service is not in this cloud's catalog for the selected region and interface.",
        ),
        (
            (ksa_exc.MissingRequiredOptions, ksa_exc.NoMatchingPlugin, sdk_exc.ConfigException),
            ErrorCategory.NOT_CONFIGURED,
            "OpenStack credentials are missing or incomplete for this cloud profile.",
        ),
        (
            ksa_exc.AuthorizationFailure,
            ErrorCategory.UNAUTHENTICATED,
            "Keystone authentication failed.",
        ),
        (
            (sdk_exc.NotSupported, sdk_exc.MethodNotSupported),
            ErrorCategory.UNSUPPORTED,
            "The cloud or SDK does not support this operation.",
        ),
        (
            (sdk_exc.InvalidRequest, sdk_exc.InvalidResourceQuery, sdk_exc.ValidationException),
            ErrorCategory.INVALID_ARGUMENT,
            "",
        ),
        (sdk_exc.DuplicateResource, ErrorCategory.CONFLICT, ""),
        (sdk_exc.ResourceFailure, ErrorCategory.CONFLICT, ""),
    ]
    for types_, category, fixed in simple:
        if isinstance(exc, types_):
            return ToolError(category, fixed or sanitize(str(exc)) or type(exc).__name__)

    return ToolError(
        ErrorCategory.INTERNAL,
        "Unexpected server error; the details were logged on the server.",
    )
