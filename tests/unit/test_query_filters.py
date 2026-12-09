"""Every advertised filter must reach the API.

openstacksdk drops query keys it does not know without an error, so a misnamed filter (or a
misnamed project pin) would silently widen a listing. ``tests/conftest.py`` makes unknown keys
raise; this test sets every filter of every registered resource and lists against a catch-all
mock.
"""

from __future__ import annotations

import re
import typing
from typing import Any

import pytest
from openstack import exceptions, resource

from openstack_mcp.app import all_tool_specs
from openstack_mcp.config.settings import load_settings
from openstack_mcp.core.execution import ExecutionContext
from openstack_mcp.core.scope import resolve_scope
from openstack_mcp.security.policy import Risk
from openstack_mcp.services.base import REGISTRY
from openstack_mcp.services.catalog import BY_TYPE, SdkSupport
from tests.conftest import PROJECT_A, FakeCloud, make_settings
from tests.unit.test_extended_tools import extended_versions
from tests.unit.test_service_tools import versions

UUID = "00000000-0000-0000-0000-0000000000ff"


def test_strict_query_fixture_is_active() -> None:
    params = resource.QueryParameters("known")
    with pytest.raises(exceptions.InvalidResourceQuery):
        params._validate({"unknown": 1})


def _dummy(annotation: Any) -> Any:
    args = [a for a in typing.get_args(annotation) if a is not type(None)]
    origin = typing.get_origin(annotation)
    if origin is typing.Literal:
        return args[0]
    if args and origin is not typing.Literal:
        inner = args[0]
        if typing.get_origin(inner) is typing.Literal:
            return typing.get_args(inner)[0]
        annotation = inner
    if annotation is bool:
        return True
    if annotation is int:
        return 1
    return UUID


def _all_resources() -> list[str]:
    all_tool_specs(
        load_settings({"OPENSTACK_MCP_READ_ONLY": "false", "OPENSTACK_MCP_MAX_RISK": "high"}),
        Risk.HIGH,
    )
    return sorted(REGISTRY.resources)


def _list(fake_cloud: FakeCloud, key: str, extra: dict[str, Any]) -> None:
    desc = REGISTRY.resources[key]
    fake_cloud.mocker.register_uri(requests_any(), re.compile(r"https://(?!keystone).*"), json={})
    versions(fake_cloud)
    extended_versions(fake_cloud)
    settings = make_settings(clouds=[{"name": "test"}])
    scope = resolve_scope(settings, None, None, None)
    conn = fake_cloud.connection_factory(settings.profiles["test"], None)
    ctx = ExecutionContext(settings, scope, conn=conn, project_id=PROJECT_A)
    query = {name: _dummy(f.annotation) for name, f in desc.filters.model_fields.items()}
    query.update({"limit": 2, "marker": UUID} if desc.marker_supported else {})
    query.update(extra)
    try:
        list(desc.list_fn(ctx, query, UUID if desc.parent else None))
    except exceptions.InvalidResourceQuery:
        raise
    except Exception:  # noqa: BLE001, S110  # empty mock bodies; only unknown keys matter here
        pass


def _sdk_resources() -> list[str]:
    """Resources listed through SDK queries. Adapter-only services use declared REST calls; their
    filters are checked on the wire in tests/unit/test_declared_services.py."""
    return [
        k
        for k in _all_resources()
        if (info := BY_TYPE.get(REGISTRY.resources[k].service_type)) is None
        or info.sdk != SdkSupport.ADAPTER
    ]


@pytest.mark.parametrize("key", _sdk_resources())
def test_every_filter_is_a_known_query_key(fake_cloud: FakeCloud, key: str) -> None:
    try:
        _list(fake_cloud, key, {})
    except exceptions.InvalidResourceQuery as exc:
        pytest.fail(f"{key}: the SDK does not know {exc.extra_data}")


# Placement traits use their own list(): unknown keys become client-side filters, not dropped.
OWN_LIST = {"placement.trait"}


@pytest.mark.parametrize(
    "key",
    [
        k
        for k in _sdk_resources()
        if REGISTRY.resources[k].filters.model_fields and k not in OWN_LIST
    ],
)
def test_filter_check_reaches_the_sdk(fake_cloud: FakeCloud, key: str) -> None:
    """Guards the test above: a planted unknown key must be caught for every filtered resource."""
    with pytest.raises(exceptions.InvalidResourceQuery):
        _list(fake_cloud, key, {"planted_unknown_key": "x"})


def requests_any() -> str:
    import requests_mock

    return requests_mock.ANY
