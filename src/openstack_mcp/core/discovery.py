"""Runtime discovery: catalog, API versions and service capability states.

Every function here performs network I/O and runs in a worker thread.
"""

from __future__ import annotations

import logging
from enum import StrEnum
from typing import Any

from keystoneauth1 import exceptions as ksa_exc
from openstack import exceptions as sdk_exc
from pydantic import BaseModel, Field

from openstack_mcp.services.catalog import BY_TYPE, ServiceInfo, official_type

log = logging.getLogger(__name__)


class ServiceState(StrEnum):
    NOT_IN_CATALOG = "not_in_catalog"
    UNAUTHORIZED = "unauthorized"
    UNREACHABLE = "unreachable"
    AVAILABLE = "available"
    UNKNOWN_SERVICE = "unknown_service"


class Endpoint(BaseModel):
    interface: str
    region: str | None
    url: str


class CatalogEntry(BaseModel):
    type: str = Field(description="Service type as registered in the catalog.")
    official_type: str = Field(description="Official OpenStack service type.")
    name: str | None
    endpoints: list[Endpoint]


class VersionInfo(BaseModel):
    service_type: str
    state: ServiceState
    url: str | None = None
    api_version: str | None = Field(default=None, description="Major.minor of the endpoint.")
    min_microversion: str | None = None
    max_microversion: str | None = None
    detail: str | None = None


class AuthInfo(BaseModel):
    user_id: str | None
    project_id: str | None
    project_name: str | None
    project_domain_id: str | None
    roles: list[str]
    system_scoped: bool
    expires_at: str | None


def _access(conn: Any) -> Any:
    return conn.session.auth.get_access(conn.session)


def auth_info(conn: Any) -> AuthInfo:
    access = _access(conn)
    expires = getattr(access, "expires", None)
    return AuthInfo(
        user_id=getattr(access, "user_id", None),
        project_id=getattr(access, "project_id", None),
        project_name=getattr(access, "project_name", None),
        project_domain_id=getattr(access, "project_domain_id", None),
        roles=sorted(getattr(access, "role_names", None) or []),
        system_scoped=bool(getattr(access, "system_scoped", False)),
        expires_at=expires.isoformat() if expires is not None else None,
    )


def catalog(conn: Any, region: str | None) -> list[CatalogEntry]:
    raw = _access(conn).service_catalog.catalog or []
    entries: list[CatalogEntry] = []
    for service in raw:
        stype = service.get("type", "")
        endpoints = []
        for ep in service.get("endpoints", []):
            ep_region = ep.get("region_id") or ep.get("region")
            if region and ep_region and ep_region != region:
                continue
            endpoints.append(
                Endpoint(
                    interface=ep.get("interface", "public"),
                    region=ep_region,
                    url=ep.get("url", ""),
                )
            )
        if endpoints:
            entries.append(
                CatalogEntry(
                    type=stype,
                    official_type=official_type(stype),
                    name=service.get("name"),
                    endpoints=endpoints,
                )
            )
    return sorted(entries, key=lambda e: e.official_type)


def _fmt(version: Any) -> str | None:
    if not version:
        return None
    if isinstance(version, tuple):
        if any(isinstance(v, float) for v in version):  # LATEST sentinel
            return None
        return ".".join(str(v) for v in version)
    return str(version)


def endpoint_version(conn: Any, info: ServiceInfo) -> VersionInfo:
    """Query an endpoint's version document through the SDK adapter for that service."""
    if info.sdk_attr is None:
        return VersionInfo(
            service_type=info.service_type,
            state=ServiceState.AVAILABLE,
            detail="openstacksdk has no adapter for this service type.",
        )
    try:
        adapter = getattr(conn, info.sdk_attr)
        data = adapter.get_endpoint_data()
    except (ksa_exc.EndpointNotFound, sdk_exc.EndpointNotFound, ksa_exc.EmptyCatalog):
        return VersionInfo(service_type=info.service_type, state=ServiceState.NOT_IN_CATALOG)
    except (ksa_exc.Unauthorized, ksa_exc.Forbidden, sdk_exc.ForbiddenException):
        return VersionInfo(service_type=info.service_type, state=ServiceState.UNAUTHORIZED)
    except (ksa_exc.ConnectionError, ksa_exc.DiscoveryFailure, ksa_exc.HttpError) as exc:
        return VersionInfo(
            service_type=info.service_type,
            state=ServiceState.UNREACHABLE,
            detail=type(exc).__name__,
        )
    except sdk_exc.SDKException as exc:
        return VersionInfo(
            service_type=info.service_type,
            state=ServiceState.UNREACHABLE,
            detail=type(exc).__name__,
        )
    if data is None:
        return VersionInfo(service_type=info.service_type, state=ServiceState.NOT_IN_CATALOG)
    return VersionInfo(
        service_type=info.service_type,
        state=ServiceState.AVAILABLE,
        url=getattr(data, "url", None),
        api_version=_fmt(getattr(data, "api_version", None)),
        min_microversion=_fmt(getattr(data, "min_microversion", None)),
        max_microversion=_fmt(getattr(data, "max_microversion", None)),
    )


def service_info(service_type: str) -> ServiceInfo | None:
    return BY_TYPE.get(official_type(service_type))
