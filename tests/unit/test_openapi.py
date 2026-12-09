"""Declared REST calls against the pinned codegenerator OpenAPI index (ADR-007).

scripts/openapi/index.json is derived from the specs named in scripts/openapi/pin.json by
scripts/openapi/build_index.py. Services the codegenerator publishes no spec for are listed in
NO_SPEC; when one gains a spec, this test makes its declarations checked.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

import pytest

import openstack_mcp.tools.extended  # noqa: F401  # registers every adapter
from openstack_mcp.services import rest
from openstack_mcp.services.base import REGISTRY
from openstack_mcp.services.catalog import BY_TYPE, SdkSupport

ROOT = Path(__file__).resolve().parents[2] / "scripts" / "openapi"
INDEX: dict[str, Any] = json.loads((ROOT / "index.json").read_text())
NO_SPEC = {"alarm", "rating", "application-container", "reservation"}


def _norm(path: str) -> str:
    return re.sub(r"\{[^}]+\}", "{}", path).rstrip("/") or "/"


def _ver(value: str | None) -> tuple[int, ...] | None:
    return tuple(int(x) for x in value.split(".")) if value else None


def _spec(service: str, major: str) -> dict[str, Any]:
    return INDEX["services"][service][major]


def _op(call: rest.RestCall) -> dict[str, Any] | None:
    for op in _spec(call.service_type, call.api_version)["operations"]:
        if op["method"] == call.method and _norm(op["path"]) == _norm(call.path):
            return op
    return None


CHECKED = [c for c in rest.DECLARED if c.service_type in INDEX["services"]]


def test_the_index_matches_the_pin() -> None:
    assert INDEX["pin"] == json.loads((ROOT / "pin.json").read_text())


def test_services_without_a_spec_are_known() -> None:
    declared = {c.service_type for c in rest.DECLARED}
    assert declared - set(INDEX["services"]) == NO_SPEC
    assert CHECKED, "no declared call is checked against a spec"


@pytest.mark.parametrize("call", CHECKED, ids=lambda c: f"{c.method} {c.service_type}{c.path}")
def test_declared_call_exists_in_the_spec(call: rest.RestCall) -> None:
    assert call.api_version in INDEX["services"][call.service_type], "major version not in spec"
    op = _op(call)
    assert op is not None, "no such method and path in the spec"
    assert not op["deprecated"]
    if call.microversion:
        wanted = _ver(call.microversion.rsplit(" ", 1)[-1])
        assert wanted is not None
        assert wanted <= _ver(_spec(call.service_type, call.api_version)["max_microversion"])  # type: ignore[operator]
        if op["min_version"]:
            assert wanted >= _ver(op["min_version"])  # type: ignore[operator]
        if op["max_version"]:
            assert wanted <= _ver(op["max_version"])  # type: ignore[operator]


ADAPTER_RESOURCES = [
    d
    for d in REGISTRY.resources.values()
    if (info := BY_TYPE.get(d.service_type)) is not None and info.sdk == SdkSupport.ADAPTER
]


@pytest.mark.parametrize("desc", ADAPTER_RESOURCES, ids=lambda d: d.key)
def test_rest_backed_lists_name_their_call(desc: Any) -> None:
    assert desc.declared_list is not None
    assert desc.declared_list.method == "GET"
    assert desc.declared_list.service_type == desc.service_type


@pytest.mark.parametrize(
    "desc",
    [d for d in ADAPTER_RESOURCES if d.service_type in INDEX["services"]],
    ids=lambda d: d.key,
)
def test_rest_backed_filters_are_spec_query_parameters(desc: Any) -> None:
    op = _op(desc.declared_list)
    assert op is not None
    sent = set(desc.filters.model_fields) | (
        {"limit", "marker"} if desc.marker_supported else set()
    )
    assert sent <= set(op["query"]), sent - set(op["query"])
