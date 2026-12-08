"""Context tools: where am I, what exists, what is supported. All READ."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from openstack_mcp.core.discovery import (
    AuthInfo,
    CatalogEntry,
    ServiceState,
    VersionInfo,
    auth_info,
    catalog,
    endpoint_version,
    service_info,
)
from openstack_mcp.core.errors import ErrorCategory, ToolError
from openstack_mcp.core.execution import ExecutionContext
from openstack_mcp.core.scope import ScopeArgs
from openstack_mcp.security.policy import RISK_DESCRIPTIONS, Risk
from openstack_mcp.services.catalog import BY_TYPE, SERVICES
from openstack_mcp.services.registry import IMPLEMENTATION, SupportLevel
from openstack_mcp.tools.spec import ToolSpec

# --------------------------------------------------------------------------- list_clouds


class NoArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")


class CloudSummary(BaseModel):
    name: str
    is_default: bool
    source: Literal["clouds.yaml", "environment"]
    regions: list[str] = Field(description="Allowed regions; empty means the cloud default only.")
    default_region: str | None
    projects: list[str] = Field(
        description="Allowed project IDs; empty means the credential's own project only."
    )
    max_risk: str
    risk_levels: dict[str, str]


class CloudList(BaseModel):
    clouds: list[CloudSummary]


def _list_clouds(ctx: ExecutionContext, args: NoArgs) -> CloudList:
    default = ctx.settings.default_cloud_name
    clouds = []
    for p in ctx.settings.clouds:
        allowed = p.policy.effective_max_risk
        clouds.append(
            CloudSummary(
                name=p.name,
                is_default=p.name == default,
                source="clouds.yaml" if p.os_cloud else "environment",
                regions=list(p.regions),
                default_region=p.effective_default_region,
                projects=list(p.projects),
                max_risk=allowed.label,
                risk_levels={r.label: RISK_DESCRIPTIONS[r] for r in Risk if r <= allowed},
            )
        )
    return CloudList(clouds=clouds)


LIST_CLOUDS = ToolSpec(
    name="list_clouds",
    title="List configured clouds",
    description="List the cloud profiles this server may act on, with allowed regions, projects "
    "and the maximum operation risk. Contains no credentials. Call this first when unsure "
    "which cloud or project to use.",
    input_model=NoArgs,
    output_model=CloudList,
    risk=Risk.READ,
    toolset="context",
    handler=_list_clouds,
    uses_cloud=False,
    idempotent=True,
)

# --------------------------------------------------------------------------- get_execution_scope


class ScopeDetails(BaseModel):
    auth: AuthInfo
    max_risk: str


def _get_execution_scope(ctx: ExecutionContext, args: ScopeArgs) -> ScopeDetails:
    return ScopeDetails(
        auth=auth_info(ctx.conn), max_risk=ctx.profile.policy.effective_max_risk.label
    )


GET_EXECUTION_SCOPE = ToolSpec(
    name="get_execution_scope",
    title="Show the current identity and scope",
    description="Authenticate and show the user, project, roles and token expiry the server "
    "acts with in the selected cloud, region and project.",
    input_model=ScopeArgs,
    output_model=ScopeDetails,
    risk=Risk.READ,
    toolset="context",
    handler=_get_execution_scope,
    service_type="identity",
    idempotent=True,
)

# --------------------------------------------------------------------------- get_openstack_catalog


class CatalogArgs(ScopeArgs):
    interface: Literal["public", "internal", "admin"] | None = Field(
        default=None, description="Only endpoints of this interface."
    )


class CatalogResult(BaseModel):
    services: list[CatalogEntry]


def _get_catalog(ctx: ExecutionContext, args: CatalogArgs) -> CatalogResult:
    entries = catalog(ctx.conn, ctx.scope.region if ctx.scope else None)
    if args.interface:
        for e in entries:
            e.endpoints = [ep for ep in e.endpoints if ep.interface == args.interface]
        entries = [e for e in entries if e.endpoints]
    return CatalogResult(services=entries)


GET_OPENSTACK_CATALOG = ToolSpec(
    name="get_openstack_catalog",
    title="Show the service catalog",
    description="List the services and endpoints in the token's service catalog for the "
    "selected region.",
    input_model=CatalogArgs,
    output_model=CatalogResult,
    risk=Risk.READ,
    toolset="context",
    handler=_get_catalog,
    service_type="identity",
    idempotent=True,
)

# --------------------------------------------------------------------------- capabilities


class ServiceCapability(BaseModel):
    service_type: str
    project: str
    in_catalog: bool
    state: ServiceState | None = Field(
        default=None, description="Endpoint state; only set when probe=true."
    )
    server_support: SupportLevel = Field(description="What this MCP server implements.")
    sdk_support: str
    resources: list[str]
    operations: list[str]
    max_microversion: str | None = None


class CapabilitiesArgs(ScopeArgs):
    probe: bool = Field(
        default=False,
        description="Also query each catalog endpoint's version document (one request per "
        "service). Without it, only the catalog is read.",
    )


class CapabilitiesResult(BaseModel):
    services: list[ServiceCapability]
    not_in_catalog: list[str] = Field(
        description="Known OpenStack service types absent from this cloud's catalog."
    )


def _get_capabilities(ctx: ExecutionContext, args: CapabilitiesArgs) -> CapabilitiesResult:
    present = {e.official_type for e in catalog(ctx.conn, ctx.scope.region if ctx.scope else None)}
    services: list[ServiceCapability] = []
    for info in SERVICES:
        if info.service_type not in present:
            continue
        version: VersionInfo | None = endpoint_version(ctx.conn, info) if args.probe else None
        services.append(
            ServiceCapability(
                service_type=info.service_type,
                project=info.project,
                in_catalog=True,
                state=version.state if version else None,
                server_support=IMPLEMENTATION.level(info.service_type),
                sdk_support=info.sdk.value,
                resources=IMPLEMENTATION.resources(info.service_type),
                operations=IMPLEMENTATION.operations(info.service_type),
                max_microversion=version.max_microversion if version else None,
            )
        )
    missing = sorted(s.service_type for s in SERVICES if s.service_type not in present)
    return CapabilitiesResult(services=services, not_in_catalog=missing)


GET_SERVICE_CAPABILITIES = ToolSpec(
    name="get_service_capabilities",
    title="Report service capabilities",
    description="For each OpenStack service in this cloud's catalog, report what this server "
    "implements, the openstacksdk support, and (with probe=true) whether the endpoint answers "
    "and its maximum microversion.",
    input_model=CapabilitiesArgs,
    output_model=CapabilitiesResult,
    risk=Risk.READ,
    toolset="context",
    handler=_get_capabilities,
    idempotent=True,
)

# --------------------------------------------------------------------------- get_api_versions

ServiceTypeName = Literal[tuple(sorted(BY_TYPE))]  # type: ignore[valid-type]


class ApiVersionArgs(ScopeArgs):
    service_type: ServiceTypeName = Field(description="Official OpenStack service type.")  # type: ignore[valid-type]


class ApiVersionResult(BaseModel):
    version: VersionInfo
    extensions: list[str] | None = Field(
        default=None, description="Neutron API extension aliases (network service only)."
    )


def _get_api_versions(ctx: ExecutionContext, args: ApiVersionArgs) -> ApiVersionResult:
    info = service_info(args.service_type)
    if info is None:
        raise ToolError(ErrorCategory.INVALID_ARGUMENT, "Unknown service type.")
    version = endpoint_version(ctx.conn, info)
    extensions = None
    if info.service_type == "network" and version.state == ServiceState.AVAILABLE:
        extensions = sorted(e.alias for e in ctx.conn.network.extensions())
    return ApiVersionResult(version=version, extensions=extensions)


GET_API_VERSIONS = ToolSpec(
    name="get_api_versions",
    title="Show API versions of a service",
    description="Query a service's version document: endpoint URL, API version and the "
    "supported microversion range. For the network service, also list API extensions.",
    input_model=ApiVersionArgs,
    output_model=ApiVersionResult,
    risk=Risk.READ,
    toolset="context",
    handler=_get_api_versions,
    idempotent=True,
)

CONTEXT_TOOLS: tuple[ToolSpec, ...] = (
    LIST_CLOUDS,
    GET_EXECUTION_SCOPE,
    GET_OPENSTACK_CATALOG,
    GET_SERVICE_CAPABILITIES,
    GET_API_VERSIONS,
)
