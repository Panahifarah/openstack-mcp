"""Discovery helpers: catalog filtering, version formatting, endpoint states."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest
from keystoneauth1 import discover
from keystoneauth1 import exceptions as ksa_exc
from openstack import exceptions as sdk_exc

from openstack_mcp.core.discovery import ServiceState, catalog, endpoint_version
from openstack_mcp.services.catalog import BY_TYPE, ServiceInfo


def conn_with_catalog(services: list[dict[str, Any]]) -> Any:
    access = SimpleNamespace(service_catalog=SimpleNamespace(catalog=services))
    auth = SimpleNamespace(get_access=lambda session: access)
    return SimpleNamespace(session=SimpleNamespace(auth=auth))


CATALOG = [
    {"type": "image", "name": "glance", "endpoints": [{"url": "https://glance"}]},
    {
        "type": "volumev3",
        "name": "cinderv3",
        "endpoints": [
            {"interface": "public", "region_id": "R1", "url": "https://cinder-r1/v3"},
            {"interface": "public", "region_id": "R2", "url": "https://cinder-r2/v3"},
        ],
    },
    {
        "type": "compute",
        "name": "nova",
        "endpoints": [{"interface": "internal", "region": "R2", "url": "https://nova-r2"}],
    },
]


def test_catalog_keeps_the_region_and_endpoints_without_one() -> None:
    entries = catalog(conn_with_catalog(CATALOG), "R1")
    assert [e.official_type for e in entries] == ["block-storage", "image"]
    volume = entries[0]
    assert (volume.type, volume.name) == ("volumev3", "cinderv3")
    assert [e.url for e in volume.endpoints] == ["https://cinder-r1/v3"]
    image = entries[1].endpoints[0]
    assert (image.interface, image.region) == ("public", None)


def test_catalog_without_region_keeps_everything() -> None:
    entries = catalog(conn_with_catalog(CATALOG), None)
    assert [e.official_type for e in entries] == ["block-storage", "compute", "image"]
    assert entries[1].endpoints[0].region == "R2"  # the old "region" key is read too
    assert catalog(conn_with_catalog([]), None) == []


def adapter_conn(result: Any) -> Any:
    def get_endpoint_data() -> Any:
        if isinstance(result, BaseException):
            raise result
        return result

    return SimpleNamespace(compute=SimpleNamespace(get_endpoint_data=get_endpoint_data))


COMPUTE = BY_TYPE["compute"]


@pytest.mark.parametrize(
    ("error", "state", "detail"),
    [
        (ksa_exc.EndpointNotFound(), ServiceState.NOT_IN_CATALOG, None),
        (sdk_exc.EndpointNotFound(), ServiceState.NOT_IN_CATALOG, None),
        (ksa_exc.EmptyCatalog(), ServiceState.NOT_IN_CATALOG, None),
        (ksa_exc.Unauthorized(), ServiceState.UNAUTHORIZED, None),
        (sdk_exc.ForbiddenException(), ServiceState.UNAUTHORIZED, None),
        (ksa_exc.ConnectFailure(), ServiceState.UNREACHABLE, "ConnectFailure"),
        (ksa_exc.DiscoveryFailure(), ServiceState.UNREACHABLE, "DiscoveryFailure"),
        (sdk_exc.SDKException("x"), ServiceState.UNREACHABLE, "SDKException"),
    ],
)
def test_endpoint_failures_map_to_states(
    error: BaseException, state: ServiceState, detail: str | None
) -> None:
    out = endpoint_version(adapter_conn(error), COMPUTE)
    assert (out.state, out.detail, out.url) == (state, detail, None)


def test_no_endpoint_data_is_not_in_catalog() -> None:
    assert endpoint_version(adapter_conn(None), COMPUTE).state is ServiceState.NOT_IN_CATALOG


def test_versions_are_formatted() -> None:
    data = SimpleNamespace(
        url="https://nova/v2.1",
        api_version=(2, 1),
        min_microversion=(2, 1),
        max_microversion="2.96",
    )
    out = endpoint_version(adapter_conn(data), COMPUTE)
    assert out.state is ServiceState.AVAILABLE
    assert (out.api_version, out.min_microversion, out.max_microversion) == ("2.1", "2.1", "2.96")


def test_latest_sentinel_and_missing_versions_are_none() -> None:
    data = SimpleNamespace(url="https://x", api_version=(2, discover.LATEST), min_microversion=None)
    out = endpoint_version(adapter_conn(data), COMPUTE)
    assert (out.api_version, out.min_microversion, out.max_microversion) == (None, None, None)


def test_service_without_sdk_adapter_is_not_probed() -> None:
    info = ServiceInfo("rating", "cloudkitty", None, COMPUTE.sdk, COMPUTE.versioning)
    out = endpoint_version(SimpleNamespace(), info)
    assert out.state is ServiceState.AVAILABLE
    assert out.detail == "openstacksdk has no adapter for this service type."
