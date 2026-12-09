"""The declared REST layer: fixed templates, one-segment values, explicit major versions."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any
from urllib.parse import quote

import pytest
from keystoneauth1 import exceptions as ksa_exc
from openstack import exceptions

from openstack_mcp.core.errors import ErrorCategory, ToolError
from openstack_mcp.services import rest
from tests.conftest import SERVICES, FakeCloud

CK = SERVICES["rating"]  # unversioned catalog entry
BLAZAR = SERVICES["reservation"]  # versioned catalog entry


def version(base: str, n: int) -> dict[str, Any]:
    return {
        "id": f"v{n}.0",
        "status": "CURRENT",
        "links": [{"rel": "self", "href": f"{base}/v{n}"}],
    }


def ctx_for(cloud: FakeCloud) -> Any:
    return SimpleNamespace(conn=cloud.connection_factory(None, None))  # type: ignore[arg-type]


@pytest.fixture
def two_versions(fake_cloud: FakeCloud) -> FakeCloud:
    fake_cloud.mocker.get(f"{CK}/", json={"versions": [version(CK, 1), version(CK, 2)]})
    return fake_cloud


@pytest.mark.parametrize(
    "bad",
    ["../etc", "a/b", "..", ".", "x?y=1", "x#y", "%2e%2e", "", " id", "a b", "-flag", "é"],
)
def test_values_must_be_one_plain_segment(bad: str) -> None:
    with pytest.raises(ToolError) as info:
        rest.segment(bad, "alarm_id")
    assert info.value.category == ErrorCategory.INVALID_ARGUMENT


def test_good_values_pass_unchanged() -> None:
    for good in ("1b4e28ba-2fa1-11d2-883f-0016d3cca427", "host-1.example", "a:b", "v~1"):
        assert rest.segment(good, "x") == quote(good, safe="")


@pytest.mark.parametrize(
    ("service", "api", "path"),
    [
        ("compute", "2", "/servers"),  # has an SDK proxy: use it instead
        ("rating", "v2", "/summary"),  # not a bare major version
        ("rating", "2", "summary"),  # not rooted
        ("rating", "2", "/a/../b"),
        ("rating", "2", "/summary?x=1"),
        ("rating", "2", "/x/{0}"),  # positional placeholder
    ],
)
def test_declarations_are_checked_at_import(service: str, api: str, path: str) -> None:
    with pytest.raises(ValueError, match=r"adapter-only|api_version|path|placeholder"):
        rest.RestCall(service, "GET", api, path)


def test_the_declared_major_version_is_selected(two_versions: FakeCloud) -> None:
    m = two_versions.mocker
    m.get(f"{CK}/v1/modules", json={"modules": [{"module_id": "hashmap"}]})
    m.get(f"{CK}/v2/summary", json={"results": [[1]], "columns": ["qty"]})
    ctx = ctx_for(two_versions)
    v1 = list(rest.items(ctx, rest.RestCall("rating", "GET", "1", "/modules", "modules")))
    v2 = rest.request(ctx, rest.RestCall("rating", "GET", "2", "/summary"))
    assert v1[0].module_id == "hashmap"
    assert v2["columns"] == ["qty"]


def test_a_missing_major_version_is_not_silently_replaced(two_versions: FakeCloud) -> None:
    with pytest.raises(ksa_exc.EndpointNotFound):
        rest.request(ctx_for(two_versions), rest.RestCall("rating", "GET", "3", "/summary"))


def test_a_versioned_catalog_entry_resolves_the_same_way(fake_cloud: FakeCloud) -> None:
    root = BLAZAR.rsplit("/", 1)[0]
    fake_cloud.mocker.get(f"{root}/", json={"versions": [version(root, 1)]})
    fake_cloud.mocker.get(BLAZAR, json={"version": version(root, 1)})
    fake_cloud.mocker.get(f"{BLAZAR}/leases/l-1", json={"lease": {"id": "l-1", "name": "x"}})
    lease = rest.one(
        ctx_for(fake_cloud),
        rest.RestCall("reservation", "GET", "1", "/leases/{lease_id}", "lease"),
        {"lease_id": "l-1"},
    )
    assert lease.name == "x"


def test_values_are_encoded_into_the_template_only(two_versions: FakeCloud) -> None:
    m = two_versions.mocker
    m.get(f"{CK}/v2/things/a%3Ab", json={"id": "a:b"})
    rc = rest.RestCall("rating", "GET", "2", "/things/{thing_id}")
    assert rest.request(ctx_for(two_versions), rc, {"thing_id": "a:b"})["id"] == "a:b"
    with pytest.raises(ValueError, match="expected"):  # a programming error
        rest.request(ctx_for(two_versions), rc, {"other": "x"})


def test_microversion_header_is_sent(two_versions: FakeCloud) -> None:
    m = two_versions.mocker
    m.get(f"{CK}/v2/summary", json={})
    rest.request(
        ctx_for(two_versions), rest.RestCall("rating", "GET", "2", "/summary", microversion="x 1.2")
    )
    sent = [r for r in m.request_history if r.path == "/v2/summary"]
    assert sent[-1].headers["OpenStack-API-Version"] == "x 1.2"


def test_http_errors_are_raised_not_swallowed(two_versions: FakeCloud) -> None:
    two_versions.mocker.get(f"{CK}/v2/summary", status_code=403, json={"error": "denied"})
    with pytest.raises(exceptions.ForbiddenException):
        rest.request(ctx_for(two_versions), rest.RestCall("rating", "GET", "2", "/summary"))


@pytest.mark.parametrize(
    ("body", "items_key"),
    [({"leases": {"not": "a list"}}, "leases"), ({"x": []}, None), ([1, 2], "leases")],
)
def test_unexpected_shapes_are_errors(
    two_versions: FakeCloud, body: Any, items_key: str | None
) -> None:
    two_versions.mocker.get(f"{CK}/v2/things", json=body)
    rc = rest.RestCall("rating", "GET", "2", "/things", items_key)
    with pytest.raises(ToolError) as info:
        list(rest.items(ctx_for(two_versions), rc))
    assert info.value.category == ErrorCategory.UNAVAILABLE


def test_a_non_json_body_is_an_error(two_versions: FakeCloud) -> None:
    two_versions.mocker.get(f"{CK}/v2/summary", text="<html>proxy error</html>")
    with pytest.raises(ToolError):
        rest.request(ctx_for(two_versions), rest.RestCall("rating", "GET", "2", "/summary"))
