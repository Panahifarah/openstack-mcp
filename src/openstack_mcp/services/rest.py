"""Declared REST calls for services openstacksdk has no typed resources for (ADR-004).

Every call is declared in code: service type, HTTP method, a fixed path template, the microversion
header and the key the response wraps its items in. The model never supplies a URL or a path; it
supplies typed values that fill the template's placeholders, and each value must be one plain path
segment and is percent-encoded. Requests go through the service's openstacksdk proxy (a
keystoneauth adapter), which resolves the endpoint from the catalog for the scope's region and
interface and adds the token.

Paths are relative to the root of the declared major API version. keystoneauth finds that root by
version discovery, whether the catalog lists the service with or without a version, and a cloud
that does not offer the declared major version fails with EndpointNotFound (reported as
unsupported). If the service publishes no version document, keystoneauth uses the catalog URL
unchanged; a call can then fail with not found, but never reaches a different API version.
"""

from __future__ import annotations

import re
import string
from dataclasses import dataclass, field
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any, Literal
from urllib.parse import quote

from openstack import exceptions

from openstack_mcp.core.errors import ErrorCategory, ToolError
from openstack_mcp.services.catalog import BY_TYPE, SdkSupport

if TYPE_CHECKING:
    from collections.abc import Iterator

    from openstack_mcp.core.execution import ExecutionContext

Method = Literal["GET", "POST", "PUT", "PATCH", "DELETE"]
# A mapping, or pairs when a key repeats (Aodh's q.field / q.op / q.value).
Query = dict[str, Any] | list[tuple[str, Any]]

# One path segment: no slash, no dot-segments, no query or fragment characters.
_SEGMENT = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:~-]{0,254}")
_FORMATTER = string.Formatter()
# Every declaration, for validation against the pinned OpenAPI index (tests/unit/test_openapi.py).
DECLARED: list[RestCall] = []


@dataclass(frozen=True, slots=True)
class RestCall:
    service_type: str
    method: Method
    api_version: str  # major API version, e.g. "2"
    path: str  # relative to that version's root, e.g. "/alarms/{alarm_id}"
    items_key: str | None = None  # list responses: key holding the items; None = bare array
    microversion: str | None = None  # full header value, e.g. "infra-optim 1.0"
    id_key: str | None = None  # field holding the ID when it is not "id"; copied to "id"
    placeholders: tuple[str, ...] = field(init=False)

    def __post_init__(self) -> None:
        info = BY_TYPE.get(self.service_type)
        if info is None or info.sdk != SdkSupport.ADAPTER or not info.sdk_attr:
            raise ValueError(f"{self.service_type} is not an adapter-only service")
        if not self.api_version.isdigit():
            raise ValueError(f"api_version must be a major version, got {self.api_version!r}")
        if not self.path.startswith("/") or any(c in self.path for c in "?#") or ".." in self.path:
            raise ValueError(f"bad path template {self.path!r}")
        names = tuple(n for _, n, _, _ in _FORMATTER.parse(self.path) if n is not None)
        if any(not n.isidentifier() for n in names):
            raise ValueError(f"bad placeholder in {self.path!r}")
        object.__setattr__(self, "placeholders", names)
        DECLARED.append(self)


def segment(value: str, name: str) -> str:
    if not _SEGMENT.fullmatch(value) or value in {".", ".."}:
        raise ToolError(
            ErrorCategory.INVALID_ARGUMENT,
            f"{name} must be a plain identifier (letters, digits, '.', '_', ':', '~', '-').",
        )
    return quote(value, safe="")


def _path(rc: RestCall, values: dict[str, str]) -> str:
    if set(values) != set(rc.placeholders):
        raise ValueError(f"{rc.path}: expected {rc.placeholders}, got {sorted(values)}")
    return rc.path.format(**{k: segment(v, k) for k, v in values.items()})


def request(
    ctx: ExecutionContext,
    rc: RestCall,
    values: dict[str, str] | None = None,
    *,
    query: Query | None = None,
    body: Any = None,
) -> Any:
    """Send one declared call and return the decoded JSON body (None when empty)."""
    proxy = getattr(ctx.conn, BY_TYPE[rc.service_type].sdk_attr or "")
    headers = {"Accept": "application/json"}
    if rc.microversion:
        headers["OpenStack-API-Version"] = rc.microversion
    kwargs: dict[str, Any] = {
        "headers": headers,
        "endpoint_filter": {
            "min_version": rc.api_version,
            "max_version": f"{rc.api_version}.latest",
        },
    }
    if query:
        kwargs["params"] = query
    if body is not None:
        kwargs["json"] = body
    response = proxy.request(_path(rc, values or {}), rc.method, **kwargs)
    exceptions.raise_from_response(response)
    if response.status_code == 204 or not response.content:
        return None
    try:
        return response.json()
    except ValueError as exc:
        raise ToolError(
            ErrorCategory.UNAVAILABLE, f"{rc.service_type} returned a body that is not JSON."
        ) from exc


def items(
    ctx: ExecutionContext,
    rc: RestCall,
    values: dict[str, str] | None = None,
    *,
    query: Query | None = None,
) -> Iterator[SimpleNamespace]:
    """A declared list call; items become attribute objects like SDK resources."""
    data = request(ctx, rc, values, query=query)
    if rc.items_key is None:
        found = data
    else:
        found = data.get(rc.items_key) if isinstance(data, dict) else None
    if not isinstance(found, list):
        raise ToolError(
            ErrorCategory.UNAVAILABLE,
            f"{rc.service_type} returned an unexpected list shape for {rc.path}.",
        )
    for item in found:
        if isinstance(item, dict):
            yield _obj(rc, item)


def one(
    ctx: ExecutionContext,
    rc: RestCall,
    values: dict[str, str],
    *,
    query: Query | None = None,
) -> SimpleNamespace:
    data = request(ctx, rc, values, query=query)
    if rc.items_key and isinstance(data, dict):
        data = data.get(rc.items_key)
    if not isinstance(data, dict):
        raise ToolError(
            ErrorCategory.UNAVAILABLE,
            f"{rc.service_type} returned an unexpected object shape for {rc.path}.",
        )
    return _obj(rc, data)


def _obj(rc: RestCall, data: dict[str, Any]) -> SimpleNamespace:
    # Keys such as CloudKitty's "hot-config" are not identifiers; SdkModel.sdk_names maps them.
    obj = SimpleNamespace(**{str(k): v for k, v in data.items()})
    if rc.id_key:
        obj.id = data.get(rc.id_key)
    return obj
