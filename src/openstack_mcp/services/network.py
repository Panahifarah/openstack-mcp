"""Neutron (network) adapter.

Neutron returns every project's resources to an admin credential, so project-owned listings
always send the call's ``project_id``. Network listings choose a ``visibility`` instead: the
project's own networks, shared networks, or external networks. There is no "all projects".
"""

from __future__ import annotations

import ipaddress
from itertools import islice
from typing import TYPE_CHECKING, Any, Literal

from pydantic import Field, field_validator

from openstack_mcp.core.errors import ErrorCategory, ToolError
from openstack_mcp.security.policy import Risk
from openstack_mcp.services.base import (
    REGISTRY,
    ActionResult,
    Args,
    OperationDescriptor,
    ResourceDescriptor,
    SdkModel,
    Uuid,
    count_upto,
    done,
    ensure_owned,
    own_project,
    owned_target,
)
from openstack_mcp.tools.spec import Target

if TYPE_CHECKING:
    from openstack_mcp.core.execution import ExecutionContext

SERVICE = "network"
OPEN_PREFIXES = {"0.0.0.0/0", "::/0"}

# --------------------------------------------------------------------------- models


class Network(SdkModel):
    id: str
    name: str | None = None
    status: str | None = None
    project_id: str | None = None
    subnet_ids: list[str] | None = None
    is_shared: bool | None = None
    is_router_external: bool | None = None
    is_admin_state_up: bool | None = None
    is_port_security_enabled: bool | None = None
    mtu: int | None = None
    availability_zones: list[str] | None = None
    provider_network_type: str | None = Field(default=None, description="Admin only.")
    provider_physical_network: str | None = Field(default=None, description="Admin only.")
    provider_segmentation_id: Any = Field(default=None, description="Admin only.")
    description: str | None = None
    tags: list[str] | None = None
    created_at: str | None = None


class Subnet(SdkModel):
    id: str
    name: str | None = None
    network_id: str | None = None
    cidr: str | None = None
    ip_version: int | None = None
    gateway_ip: str | None = None
    is_dhcp_enabled: bool | None = None
    allocation_pools: list[dict[str, Any]] | None = None
    dns_nameservers: list[str] | None = None
    host_routes: list[dict[str, Any]] | None = None
    project_id: str | None = None
    description: str | None = None
    tags: list[str] | None = None


class Port(SdkModel):
    id: str
    name: str | None = None
    status: str | None = None
    network_id: str | None = None
    mac_address: str | None = None
    fixed_ips: list[dict[str, Any]] | None = None
    device_id: str | None = None
    device_owner: str | None = None
    security_group_ids: list[str] | None = None
    is_port_security_enabled: bool | None = None
    is_admin_state_up: bool | None = None
    allowed_address_pairs: list[dict[str, Any]] | None = None
    binding_vnic_type: str | None = None
    binding_host_id: str | None = Field(default=None, description="Admin only.")
    project_id: str | None = None
    description: str | None = None
    tags: list[str] | None = None


class Router(SdkModel):
    id: str
    name: str | None = None
    status: str | None = None
    external_gateway_info: dict[str, Any] | None = None
    routes: list[dict[str, Any]] | None = None
    is_admin_state_up: bool | None = None
    is_distributed: bool | None = None
    is_ha: bool | None = None
    availability_zones: list[str] | None = None
    project_id: str | None = None
    description: str | None = None
    tags: list[str] | None = None


class FloatingIp(SdkModel):
    id: str
    floating_ip_address: str | None = None
    fixed_ip_address: str | None = None
    floating_network_id: str | None = None
    port_id: str | None = None
    router_id: str | None = None
    status: str | None = None
    port_details: dict[str, Any] | None = None
    dns_name: str | None = None
    project_id: str | None = None
    description: str | None = None
    tags: list[str] | None = None


class SecurityGroupRule(SdkModel):
    id: str
    security_group_id: str | None = None
    direction: str | None = None
    ether_type: str | None = None
    protocol: str | None = None
    port_range_min: int | None = None
    port_range_max: int | None = None
    remote_ip_prefix: str | None = None
    remote_group_id: str | None = None
    description: str | None = None
    project_id: str | None = None


class SecurityGroup(SdkModel):
    id: str
    name: str | None = None
    description: str | None = None
    stateful: bool | None = None
    is_shared: bool | None = None
    project_id: str | None = None
    security_group_rules: list[dict[str, Any]] | None = None
    tags: list[str] | None = None


class Agent(SdkModel):
    id: str
    agent_type: str | None = None
    binary: str | None = None
    host: str | None = None
    availability_zone: str | None = None
    is_alive: bool | None = None
    is_admin_state_up: bool | None = None
    last_heartbeat_at: str | None = None


class IpAvailability(SdkModel):
    network_id: str
    network_name: str | None = None
    project_id: str | None = None
    total_ips: int | None = None
    used_ips: int | None = None
    subnet_ip_availability: list[dict[str, Any]] | None = None


# --------------------------------------------------------------------------- filters


class NetworkFilters(Args):
    visibility: Literal["project", "shared", "external"] = Field(
        default="project",
        description="project: networks owned by the project; shared: networks shared with "
        "it; external: networks usable for router gateways and floating IPs.",
    )
    name: str | None = Field(default=None, max_length=255)
    status: str | None = Field(default=None, max_length=32)
    tags: str | None = Field(default=None, max_length=255, description="Comma-separated.")


class SubnetFilters(Args):
    network_id: Uuid | None = Field(
        default=None, description="Subnets of this network (also of shared networks)."
    )
    name: str | None = Field(default=None, max_length=255)
    ip_version: Literal[4, 6] | None = None
    cidr: str | None = Field(default=None, max_length=64)


class PortFilters(Args):
    network_id: Uuid | None = None
    device_id: str | None = Field(default=None, max_length=255, description="e.g. a server ID.")
    device_owner: str | None = Field(default=None, max_length=255)
    status: str | None = Field(default=None, max_length=32)
    name: str | None = Field(default=None, max_length=255)
    mac_address: str | None = Field(default=None, max_length=32)


class NameFilter(Args):
    name: str | None = Field(default=None, max_length=255)


class FloatingIpFilters(Args):
    floating_ip_address: str | None = Field(default=None, max_length=64)
    port_id: Uuid | None = None
    floating_network_id: Uuid | None = None
    status: str | None = Field(default=None, max_length=32)


class RuleFilters(Args):
    security_group_id: Uuid | None = None
    direction: Literal["ingress", "egress"] | None = None
    protocol: str | None = Field(default=None, max_length=32)


class AgentFilters(Args):
    agent_type: str | None = Field(default=None, max_length=64)
    host: str | None = Field(default=None, max_length=255)
    is_alive: bool | None = None


# --------------------------------------------------------------------------- resources


def _networks(ctx: ExecutionContext, q: dict[str, Any], parent: str | None) -> Any:
    query = dict(q)
    visibility = query.pop("visibility", "project")
    if visibility == "shared":
        query["is_shared"] = True
    elif visibility == "external":
        query["is_router_external"] = True
    else:
        query = own_project(ctx, query)
    return ctx.conn.network.networks(**query)


def _subnets(ctx: ExecutionContext, q: dict[str, Any], parent: str | None) -> Any:
    query = q if q.get("network_id") else own_project(ctx, q)
    return ctx.conn.network.subnets(**query)


def _own_list(method: str) -> Any:
    def list_fn(ctx: ExecutionContext, q: dict[str, Any], parent: str | None) -> Any:
        return getattr(ctx.conn.network, method)(**own_project(ctx, q))

    return list_fn


REGISTRY.resource(
    ResourceDescriptor(
        SERVICE,
        "network",
        "Networks: the project's own, shared, or external.",
        Network,
        list_fn=_networks,
        get_fn=lambda ctx, i, p: ctx.conn.network.get_network(i),
        filters=NetworkFilters,
        marker_supported=True,
    )
)
REGISTRY.resource(
    ResourceDescriptor(
        SERVICE,
        "subnet",
        "Subnets of the project, or of one network.",
        Subnet,
        list_fn=_subnets,
        get_fn=lambda ctx, i, p: ctx.conn.network.get_subnet(i),
        filters=SubnetFilters,
        marker_supported=True,
    )
)
REGISTRY.resource(
    ResourceDescriptor(
        SERVICE,
        "port",
        "Ports of the project.",
        Port,
        list_fn=_own_list("ports"),
        get_fn=lambda ctx, i, p: ctx.conn.network.get_port(i),
        filters=PortFilters,
        marker_supported=True,
        owner_attr="project_id",
    )
)
REGISTRY.resource(
    ResourceDescriptor(
        SERVICE,
        "router",
        "Routers of the project.",
        Router,
        list_fn=_own_list("routers"),
        get_fn=lambda ctx, i, p: ctx.conn.network.get_router(i),
        filters=NameFilter,
        marker_supported=True,
        owner_attr="project_id",
    )
)
REGISTRY.resource(
    ResourceDescriptor(
        SERVICE,
        "floating_ip",
        "Floating IPs of the project.",
        FloatingIp,
        list_fn=_own_list("ips"),
        get_fn=lambda ctx, i, p: ctx.conn.network.get_ip(i),
        filters=FloatingIpFilters,
        marker_supported=True,
        owner_attr="project_id",
    )
)
REGISTRY.resource(
    ResourceDescriptor(
        SERVICE,
        "security_group",
        "Security groups of the project, with their rules.",
        SecurityGroup,
        list_fn=_own_list("security_groups"),
        get_fn=lambda ctx, i, p: ctx.conn.network.get_security_group(i),
        filters=NameFilter,
        marker_supported=True,
        owner_attr="project_id",
    )
)
REGISTRY.resource(
    ResourceDescriptor(
        SERVICE,
        "security_group_rule",
        "Security group rules of the project.",
        SecurityGroupRule,
        list_fn=_own_list("security_group_rules"),
        get_fn=lambda ctx, i, p: ctx.conn.network.get_security_group_rule(i),
        filters=RuleFilters,
        marker_supported=True,
        owner_attr="project_id",
    )
)
REGISTRY.resource(
    ResourceDescriptor(
        SERVICE,
        "agent",
        "Neutron agents (admin).",
        Agent,
        list_fn=lambda ctx, q, p: ctx.conn.network.agents(**q),
        filters=AgentFilters,
        typical_role="admin",
    )
)
REGISTRY.resource(
    ResourceDescriptor(
        SERVICE,
        "ip_availability",
        "IP address usage per network (admin).",
        IpAvailability,
        list_fn=_own_list("network_ip_availabilities"),
        get_fn=lambda ctx, i, p: ctx.conn.network.get_network_ip_availability(i),
        typical_role="admin",
    )
)

# --------------------------------------------------------------------------- operations

TagList = list[str]


def _owned_network(ctx: ExecutionContext, network_id: str) -> Any:
    net = ctx.conn.network.get_network(network_id)
    ensure_owned(ctx, net, "project_id", "network")
    return net


def _usable_network(ctx: ExecutionContext, network_id: str) -> Any:
    """A network the project may attach to: its own, shared or external."""
    net = ctx.conn.network.get_network(network_id)
    if not (net.is_shared or net.is_router_external):
        ensure_owned(ctx, net, "project_id", "network")
    return net


# networks ----------------------------------------------------------------


class CreateNetworkArgs(Args):
    name: str = Field(min_length=1, max_length=255)
    description: str | None = Field(default=None, max_length=255)
    is_port_security_enabled: bool | None = None
    mtu: int | None = Field(default=None, ge=68, le=65535)
    tags: TagList = Field(default_factory=list, max_length=32)


def _create_network(ctx: ExecutionContext, p: CreateNetworkArgs) -> ActionResult:
    attrs = p.model_dump(exclude_none=True, exclude={"tags"})
    net = ctx.conn.network.create_network(**attrs)
    ctx.targets.append(net.id)
    if p.tags:
        ctx.conn.network.set_tags(net, p.tags)
    return done("network.network.create", "network.network", net)


class NetworkRef(Args):
    network_id: Uuid


def _network_deps(ctx: ExecutionContext, p: NetworkRef) -> list[str]:
    net = ctx.conn.network.get_network(p.network_id)
    deps = [f"{len(net.subnet_ids or [])} subnet(s) are deleted with the network"]
    ports = list(islice(ctx.conn.network.ports(network_id=p.network_id), 201))
    owners = sorted({x.device_owner or "unbound" for x in ports})
    if ports:
        shown = "200+" if len(ports) > 200 else str(len(ports))
        deps.append(f"{shown} port(s) on the network (owners: {', '.join(owners)})")
        if any(o.startswith("compute:") for o in owners):
            deps.append("servers are attached: deletion fails until their ports are removed")
    if net.is_shared:
        deps.append("the network is shared with other projects")
    return deps


def _delete_network(ctx: ExecutionContext, p: NetworkRef) -> ActionResult:
    ctx.conn.network.delete_network(p.network_id, ignore_missing=False)
    return done("network.network.delete", "network.network", rid=p.network_id)


REGISTRY.operation(
    OperationDescriptor(
        SERVICE,
        "network",
        "create",
        "Create network",
        "Creates a project network.",
        Risk.MEDIUM,
        CreateNetworkArgs,
        _create_network,
    )
)
REGISTRY.operation(
    OperationDescriptor(
        SERVICE,
        "network",
        "delete",
        "Delete network",
        "Deletes a network.",
        Risk.HIGH,
        NetworkRef,
        _delete_network,
        target=owned_target("network", lambda c, i: c.conn.network.get_network(i), "network_id"),
        dependencies=_network_deps,
        consequences=(
            "Deletes the network and its subnets.",
            "Neutron refuses while ports other than DHCP and router ports remain.",
        ),
    )
)


# subnets -----------------------------------------------------------------


class CreateSubnetArgs(Args):
    network_id: Uuid
    cidr: str = Field(max_length=64, description="e.g. 10.0.0.0/24.")
    name: str | None = Field(default=None, max_length=255)
    ip_version: Literal[4, 6] = 4
    gateway_ip: str | None = Field(default=None, max_length=64, description="Default: first IP.")
    disable_gateway: bool = False
    is_dhcp_enabled: bool = True
    dns_nameservers: list[str] = Field(default_factory=list, max_length=8)

    @field_validator("cidr")
    @classmethod
    def _cidr(cls, value: str) -> str:
        return str(ipaddress.ip_network(value, strict=True))


def _create_subnet(ctx: ExecutionContext, p: CreateSubnetArgs) -> ActionResult:
    if ipaddress.ip_network(p.cidr).version != p.ip_version:
        raise ToolError(ErrorCategory.INVALID_ARGUMENT, "cidr does not match ip_version.")
    _owned_network(ctx, p.network_id)
    attrs: dict[str, Any] = {
        "network_id": p.network_id,
        "cidr": p.cidr,
        "ip_version": p.ip_version,
        "is_dhcp_enabled": p.is_dhcp_enabled,
    }
    if p.name:
        attrs["name"] = p.name
    if p.disable_gateway:
        attrs["gateway_ip"] = None
    elif p.gateway_ip:
        attrs["gateway_ip"] = p.gateway_ip
    if p.dns_nameservers:
        attrs["dns_nameservers"] = p.dns_nameservers
    subnet = ctx.conn.network.create_subnet(**attrs)
    ctx.targets.append(subnet.id)
    return done("network.subnet.create", "network.subnet", subnet, cidr=subnet.cidr)


class SubnetRef(Args):
    subnet_id: Uuid


def _subnet_deps(ctx: ExecutionContext, p: SubnetRef) -> list[str]:
    ports = list(islice(ctx.conn.network.ports(fixed_ips=[f"subnet_id={p.subnet_id}"]), 201))
    if not ports:
        return ["no ports have addresses in this subnet"]
    owners = sorted({x.device_owner or "unbound" for x in ports})
    shown = "200+" if len(ports) > 200 else str(len(ports))
    return [f"{shown} port(s) have addresses in this subnet (owners: {', '.join(owners)})"]


def _delete_subnet(ctx: ExecutionContext, p: SubnetRef) -> ActionResult:
    ctx.conn.network.delete_subnet(p.subnet_id, ignore_missing=False)
    return done("network.subnet.delete", "network.subnet", rid=p.subnet_id)


REGISTRY.operation(
    OperationDescriptor(
        SERVICE,
        "subnet",
        "create",
        "Create subnet",
        "Creates a subnet on a project network.",
        Risk.MEDIUM,
        CreateSubnetArgs,
        _create_subnet,
    )
)
REGISTRY.operation(
    OperationDescriptor(
        SERVICE,
        "subnet",
        "delete",
        "Delete subnet",
        "Deletes a subnet.",
        Risk.HIGH,
        SubnetRef,
        _delete_subnet,
        target=owned_target("subnet", lambda c, i: c.conn.network.get_subnet(i), "subnet_id"),
        dependencies=_subnet_deps,
        consequences=("Deletes the subnet; Neutron refuses while ports still use its addresses.",),
    )
)


# ports -------------------------------------------------------------------


class CreatePortArgs(Args):
    network_id: Uuid
    name: str | None = Field(default=None, max_length=255)
    subnet_id: Uuid | None = None
    ip_address: str | None = Field(default=None, max_length=64)
    security_group_ids: list[Uuid] | None = Field(
        default=None, max_length=16, description="Default: the project's default group."
    )
    description: str | None = Field(default=None, max_length=255)


def _create_port(ctx: ExecutionContext, p: CreatePortArgs) -> ActionResult:
    _usable_network(ctx, p.network_id)
    attrs: dict[str, Any] = {"network_id": p.network_id}
    if p.name:
        attrs["name"] = p.name
    if p.description:
        attrs["description"] = p.description
    if p.subnet_id or p.ip_address:
        fixed: dict[str, str] = {}
        if p.subnet_id:
            fixed["subnet_id"] = p.subnet_id
        if p.ip_address:
            fixed["ip_address"] = str(ipaddress.ip_address(p.ip_address))
        attrs["fixed_ips"] = [fixed]
    if p.security_group_ids is not None:
        attrs["security_group_ids"] = p.security_group_ids
    port = ctx.conn.network.create_port(**attrs)
    ctx.targets.append(port.id)
    return done("network.port.create", "network.port", port, fixed_ips=port.fixed_ips)


class PortRef(Args):
    port_id: Uuid


def _port_deps(ctx: ExecutionContext, p: PortRef) -> list[str]:
    port = ctx.conn.network.get_port(p.port_id)
    deps = []
    if port.device_owner:
        deps.append(f"bound to {port.device_owner} {port.device_id}")
    if port.device_owner and port.device_owner.startswith("network:"):
        deps.append("this is an infrastructure port (router, DHCP); deleting it breaks networking")
    for fip in islice(ctx.conn.network.ips(port_id=p.port_id), 10):
        deps.append(f"floating IP {fip.floating_ip_address} is disassociated")
    return deps or ["the port is not bound to any device"]


def _delete_port(ctx: ExecutionContext, p: PortRef) -> ActionResult:
    ctx.conn.network.delete_port(p.port_id, ignore_missing=False)
    return done("network.port.delete", "network.port", rid=p.port_id)


REGISTRY.operation(
    OperationDescriptor(
        SERVICE,
        "port",
        "create",
        "Create port",
        "Creates a port on a network.",
        Risk.MEDIUM,
        CreatePortArgs,
        _create_port,
    )
)
REGISTRY.operation(
    OperationDescriptor(
        SERVICE,
        "port",
        "delete",
        "Delete port",
        "Deletes a port.",
        Risk.HIGH,
        PortRef,
        _delete_port,
        target=owned_target("port", lambda c, i: c.conn.network.get_port(i), "port_id"),
        dependencies=_port_deps,
        consequences=("A server using the port loses that network interface immediately.",),
    )
)


# routers -----------------------------------------------------------------


class CreateRouterArgs(Args):
    name: str = Field(min_length=1, max_length=255)
    external_network_id: Uuid | None = Field(
        default=None, description="Set the gateway on this external network."
    )
    description: str | None = Field(default=None, max_length=255)


def _create_router(ctx: ExecutionContext, p: CreateRouterArgs) -> ActionResult:
    attrs: dict[str, Any] = {"name": p.name}
    if p.description:
        attrs["description"] = p.description
    if p.external_network_id:
        net = ctx.conn.network.get_network(p.external_network_id)
        if not net.is_router_external:
            raise ToolError(ErrorCategory.INVALID_ARGUMENT, "That network is not external.")
        attrs["external_gateway_info"] = {"network_id": p.external_network_id}
    router = ctx.conn.network.create_router(**attrs)
    ctx.targets.append(router.id)
    return done("network.router.create", "network.router", router)


class RouterRef(Args):
    router_id: Uuid


class RouterInterfaceArgs(RouterRef):
    subnet_id: Uuid


class RouterGatewayArgs(RouterRef):
    external_network_id: Uuid


def _router_target(ctx: ExecutionContext, p: Any) -> Target:
    return owned_target("router", lambda c, i: c.conn.network.get_router(i), "router_id")(ctx, p)


def _router_deps(ctx: ExecutionContext, p: Any) -> list[str]:
    router = ctx.conn.network.get_router(p.router_id)
    deps = []
    gw = router.external_gateway_info or {}
    if gw.get("network_id"):
        deps.append(f"external gateway on network {gw['network_id']}")
    interfaces = count_upto(
        ctx.conn.network.ports(device_id=p.router_id, device_owner="network:router_interface")
    )
    deps.append(f"{interfaces} subnet interface(s)")
    fips = count_upto(ctx.conn.network.ips(**own_project(ctx, {"router_id": p.router_id})))
    if fips != "0":
        deps.append(f"{fips} floating IP(s) route through this router")
    return deps


def _delete_router(ctx: ExecutionContext, p: RouterRef) -> ActionResult:
    ctx.conn.network.delete_router(p.router_id, ignore_missing=False)
    return done("network.router.delete", "network.router", rid=p.router_id)


def _add_interface(ctx: ExecutionContext, p: RouterInterfaceArgs) -> ActionResult:
    subnet = ctx.conn.network.get_subnet(p.subnet_id)
    ensure_owned(ctx, subnet, "project_id", "subnet")
    ctx.conn.network.add_interface_to_router(p.router_id, subnet=p.subnet_id)
    return done(
        "network.router.add_interface", "network.router", rid=p.router_id, subnet_id=p.subnet_id
    )


def _remove_interface(ctx: ExecutionContext, p: RouterInterfaceArgs) -> ActionResult:
    ctx.conn.network.remove_interface_from_router(p.router_id, subnet=p.subnet_id)
    return done(
        "network.router.remove_interface", "network.router", rid=p.router_id, subnet_id=p.subnet_id
    )


def _set_gateway(ctx: ExecutionContext, p: RouterGatewayArgs) -> ActionResult:
    net = ctx.conn.network.get_network(p.external_network_id)
    if not net.is_router_external:
        raise ToolError(ErrorCategory.INVALID_ARGUMENT, "That network is not external.")
    router = ctx.conn.network.update_router(
        p.router_id, external_gateway_info={"network_id": p.external_network_id}
    )
    return done(
        "network.router.set_gateway",
        "network.router",
        router,
        external_gateway_info=router.external_gateway_info,
    )


def _clear_gateway(ctx: ExecutionContext, p: RouterRef) -> ActionResult:
    router = ctx.conn.network.update_router(p.router_id, external_gateway_info={})
    return done("network.router.clear_gateway", "network.router", router)


REGISTRY.operation(
    OperationDescriptor(
        SERVICE,
        "router",
        "create",
        "Create router",
        "Creates a router.",
        Risk.MEDIUM,
        CreateRouterArgs,
        _create_router,
        consequences=("Creates a router; with a gateway it consumes an external IP address.",),
    )
)
REGISTRY.operation(
    OperationDescriptor(
        SERVICE,
        "router",
        "delete",
        "Delete router",
        "Deletes a router.",
        Risk.HIGH,
        RouterRef,
        _delete_router,
        target=_router_target,
        dependencies=_router_deps,
        consequences=("Neutron refuses while interfaces remain; remove them first.",),
    )
)
REGISTRY.operation(
    OperationDescriptor(
        SERVICE,
        "router",
        "add_interface",
        "Add router interface",
        "Connects a subnet to a router.",
        Risk.MEDIUM,
        RouterInterfaceArgs,
        _add_interface,
        target=_router_target,
        consequences=(
            "The subnet becomes routable; with a gateway, it can reach external networks.",
        ),
    )
)
REGISTRY.operation(
    OperationDescriptor(
        SERVICE,
        "router",
        "remove_interface",
        "Remove router interface",
        "Disconnects a subnet from a router.",
        Risk.HIGH,
        RouterInterfaceArgs,
        _remove_interface,
        target=_router_target,
        dependencies=_router_deps,
        consequences=(
            "Servers on the subnet lose routed and external connectivity, including floating IPs.",
        ),
    )
)
REGISTRY.operation(
    OperationDescriptor(
        SERVICE,
        "router",
        "set_gateway",
        "Set router gateway",
        "Connects the router to an external network.",
        Risk.HIGH,
        RouterGatewayArgs,
        _set_gateway,
        target=_router_target,
        dependencies=_router_deps,
        consequences=("Subnets behind the router get outbound access to the external network.",),
    )
)
REGISTRY.operation(
    OperationDescriptor(
        SERVICE,
        "router",
        "clear_gateway",
        "Clear router gateway",
        "Disconnects the router from its external network.",
        Risk.HIGH,
        RouterRef,
        _clear_gateway,
        target=_router_target,
        dependencies=_router_deps,
        consequences=("Outbound access and floating IPs behind the router stop working.",),
    )
)


# floating IPs --------------------------------------------------------------


class CreateFloatingIpArgs(Args):
    floating_network_id: Uuid = Field(description="External network to allocate from.")
    port_id: Uuid | None = Field(default=None, description="Associate with this port at once.")
    description: str | None = Field(default=None, max_length=255)


def _create_fip(ctx: ExecutionContext, p: CreateFloatingIpArgs) -> ActionResult:
    net = ctx.conn.network.get_network(p.floating_network_id)
    if not net.is_router_external:
        raise ToolError(ErrorCategory.INVALID_ARGUMENT, "That network is not external.")
    if p.port_id:
        port = ctx.conn.network.get_port(p.port_id)
        ensure_owned(ctx, port, "project_id", "port")
    fip = ctx.conn.network.create_ip(**p.model_dump(exclude_none=True))
    ctx.targets.append(fip.id)
    return done(
        "network.floating_ip.create",
        "network.floating_ip",
        fip,
        floating_ip_address=fip.floating_ip_address,
        port_id=fip.port_id,
    )


class FloatingIpRef(Args):
    floating_ip_id: Uuid


class AssociateArgs(FloatingIpRef):
    port_id: Uuid
    fixed_ip_address: str | None = Field(default=None, max_length=64)


def _fip_target(ctx: ExecutionContext, p: Any) -> Target:
    fip = ctx.conn.network.get_ip(p.floating_ip_id)
    ensure_owned(ctx, fip, "project_id", "floating IP")
    return Target(type="floating_ip", id=fip.id, name=fip.floating_ip_address)


def _fip_deps(ctx: ExecutionContext, p: Any) -> list[str]:
    fip = ctx.conn.network.get_ip(p.floating_ip_id)
    deps = []
    if fip.port_id:
        details = fip.port_details or {}
        deps.append(
            f"currently associated with port {fip.port_id} "
            f"({details.get('device_owner', 'unknown owner')} {details.get('device_id', '')})"
        )
    else:
        deps.append("currently not associated")
    new_port = getattr(p, "port_id", None)
    if new_port:
        port = ctx.conn.network.get_port(new_port)
        ensure_owned(ctx, port, "project_id", "port")
        deps.append(f"new port {port.id} on device {port.device_owner} {port.device_id}")
        deps.append(f"security groups on the new port: {', '.join(port.security_group_ids or [])}")
    return deps


def _associate(ctx: ExecutionContext, p: AssociateArgs) -> ActionResult:
    port = ctx.conn.network.get_port(p.port_id)
    ensure_owned(ctx, port, "project_id", "port")
    attrs: dict[str, Any] = {"port_id": p.port_id}
    if p.fixed_ip_address:
        attrs["fixed_ip_address"] = p.fixed_ip_address
    fip = ctx.conn.network.update_ip(p.floating_ip_id, **attrs)
    return done(
        "network.floating_ip.associate",
        "network.floating_ip",
        fip,
        floating_ip_address=fip.floating_ip_address,
        port_id=fip.port_id,
    )


def _disassociate(ctx: ExecutionContext, p: FloatingIpRef) -> ActionResult:
    fip = ctx.conn.network.update_ip(p.floating_ip_id, port_id=None)
    return done(
        "network.floating_ip.disassociate",
        "network.floating_ip",
        fip,
        floating_ip_address=fip.floating_ip_address,
    )


def _delete_fip(ctx: ExecutionContext, p: FloatingIpRef) -> ActionResult:
    ctx.conn.network.delete_ip(p.floating_ip_id, ignore_missing=False)
    return done("network.floating_ip.delete", "network.floating_ip", rid=p.floating_ip_id)


REGISTRY.operation(
    OperationDescriptor(
        SERVICE,
        "floating_ip",
        "create",
        "Allocate floating IP",
        "Allocates a public address, optionally associated with a port.",
        Risk.MEDIUM,
        CreateFloatingIpArgs,
        _create_fip,
        consequences=(
            "Allocates a public address (quota, often billed). With port_id the port "
            "becomes reachable from outside, subject to its security groups.",
        ),
    )
)
REGISTRY.operation(
    OperationDescriptor(
        SERVICE,
        "floating_ip",
        "associate",
        "Associate floating IP",
        "Points a floating IP at a port.",
        Risk.HIGH,
        AssociateArgs,
        _associate,
        target=_fip_target,
        dependencies=_fip_deps,
        consequences=(
            "The port becomes reachable from the external network, subject to its security groups.",
            "A previous association is replaced.",
        ),
    )
)
REGISTRY.operation(
    OperationDescriptor(
        SERVICE,
        "floating_ip",
        "disassociate",
        "Disassociate floating IP",
        "Detaches a floating IP from its port.",
        Risk.HIGH,
        FloatingIpRef,
        _disassociate,
        target=_fip_target,
        dependencies=_fip_deps,
        consequences=("External access through this address stops immediately.",),
    )
)
REGISTRY.operation(
    OperationDescriptor(
        SERVICE,
        "floating_ip",
        "delete",
        "Release floating IP",
        "Releases a floating IP back to the pool.",
        Risk.HIGH,
        FloatingIpRef,
        _delete_fip,
        target=_fip_target,
        dependencies=_fip_deps,
        consequences=("The address is released; getting the same address back is not guaranteed.",),
    )
)


# security groups -------------------------------------------------------------


class CreateSecurityGroupArgs(Args):
    name: str = Field(min_length=1, max_length=255)
    description: str | None = Field(default=None, max_length=255)


def _create_sg(ctx: ExecutionContext, p: CreateSecurityGroupArgs) -> ActionResult:
    sg = ctx.conn.network.create_security_group(**p.model_dump(exclude_none=True))
    ctx.targets.append(sg.id)
    return done("network.security_group.create", "network.security_group", sg)


class SecurityGroupRef(Args):
    security_group_id: Uuid


def _sg_target(ctx: ExecutionContext, p: Any) -> Target:
    return owned_target(
        "security_group", lambda c, i: c.conn.network.get_security_group(i), "security_group_id"
    )(ctx, p)


def _sg_deps(ctx: ExecutionContext, p: Any) -> list[str]:
    sg = ctx.conn.network.get_security_group(p.security_group_id)
    deps = [f"{len(sg.security_group_rules or [])} rule(s) in the group"]
    if sg.name == "default":
        deps.append("this is the project's default security group")
    ports = count_upto(
        ctx.conn.network.ports(**own_project(ctx, {"security_group_ids": [p.security_group_id]}))
    )
    deps.append(f"{ports} port(s) use the group")
    return deps


def _delete_sg(ctx: ExecutionContext, p: SecurityGroupRef) -> ActionResult:
    ctx.conn.network.delete_security_group(p.security_group_id, ignore_missing=False)
    return done("network.security_group.delete", "network.security_group", rid=p.security_group_id)


class CreateRuleArgs(SecurityGroupRef):
    direction: Literal["ingress", "egress"] = "ingress"
    ether_type: Literal["IPv4", "IPv6"] = "IPv4"
    protocol: str | None = Field(
        default=None, max_length=16, description="tcp, udp, icmp, a number, or omitted for any."
    )
    port_range_min: int | None = Field(default=None, ge=0, le=65535)
    port_range_max: int | None = Field(default=None, ge=0, le=65535)
    remote_ip_prefix: str | None = Field(default=None, max_length=64, description="CIDR.")
    remote_group_id: Uuid | None = None
    description: str | None = Field(default=None, max_length=255)

    @field_validator("remote_ip_prefix")
    @classmethod
    def _prefix(cls, value: str | None) -> str | None:
        return None if value is None else str(ipaddress.ip_network(value, strict=False))


def _describe_rule(p: CreateRuleArgs) -> str:
    proto = p.protocol or "any protocol"
    ports = ""
    if p.port_range_min is not None:
        hi = p.port_range_max if p.port_range_max is not None else p.port_range_min
        ports = (
            f" port {p.port_range_min}"
            if hi == p.port_range_min
            else f" ports {p.port_range_min}-{hi}"
        )
    source = p.remote_ip_prefix or (
        f"group {p.remote_group_id}" if p.remote_group_id else "anywhere"
    )
    word = "from" if p.direction == "ingress" else "to"
    return f"{p.direction} {p.ether_type} {proto}{ports} {word} {source}"


def _rule_deps(ctx: ExecutionContext, p: CreateRuleArgs) -> list[str]:
    deps = [f"new rule: {_describe_rule(p)}", *_sg_deps(ctx, p)]
    open_world = p.remote_group_id is None and (
        p.remote_ip_prefix is None or p.remote_ip_prefix in OPEN_PREFIXES
    )
    if p.direction == "ingress" and open_world:
        deps.insert(0, "WARNING: this opens the ports to the whole Internet")
    return deps


def _create_rule(ctx: ExecutionContext, p: CreateRuleArgs) -> ActionResult:
    if p.remote_ip_prefix and p.remote_group_id:
        raise ToolError(
            ErrorCategory.INVALID_ARGUMENT, "Give remote_ip_prefix or remote_group_id, not both."
        )
    rule = ctx.conn.network.create_security_group_rule(**p.model_dump(exclude_none=True))
    return done(
        "network.security_group_rule.create",
        "network.security_group_rule",
        rule,
        rule=_describe_rule(p),
    )


class RuleRef(Args):
    security_group_rule_id: Uuid


def _rule_target(ctx: ExecutionContext, p: RuleRef) -> Target:
    rule = ctx.conn.network.get_security_group_rule(p.security_group_rule_id)
    ensure_owned(ctx, rule, "project_id", "security group rule")
    return Target(
        type="security_group_rule",
        id=rule.id,
        name=(
            f"{rule.direction} {rule.protocol or 'any'} {rule.port_range_min or ''}"
            f"-{rule.port_range_max or ''} {rule.remote_ip_prefix or rule.remote_group_id or 'any'}"
            f" in group {rule.security_group_id}"
        ),
    )


def _delete_rule(ctx: ExecutionContext, p: RuleRef) -> ActionResult:
    ctx.conn.network.delete_security_group_rule(p.security_group_rule_id, ignore_missing=False)
    return done(
        "network.security_group_rule.delete",
        "network.security_group_rule",
        rid=p.security_group_rule_id,
    )


REGISTRY.operation(
    OperationDescriptor(
        SERVICE,
        "security_group",
        "create",
        "Create security group",
        "Creates a security group (default rules allow only egress).",
        Risk.LOW,
        CreateSecurityGroupArgs,
        _create_sg,
    )
)
REGISTRY.operation(
    OperationDescriptor(
        SERVICE,
        "security_group",
        "delete",
        "Delete security group",
        "Deletes a security group.",
        Risk.HIGH,
        SecurityGroupRef,
        _delete_sg,
        target=_sg_target,
        dependencies=_sg_deps,
        consequences=("Neutron refuses while ports use the group.",),
    )
)
REGISTRY.operation(
    OperationDescriptor(
        SERVICE,
        "security_group_rule",
        "create",
        "Add security group rule",
        "Adds a rule to a security group.",
        Risk.HIGH,
        CreateRuleArgs,
        _create_rule,
        target=_sg_target,
        dependencies=_rule_deps,
        consequences=(
            "Traffic matching the rule is allowed on every port using the group, immediately.",
        ),
    )
)
REGISTRY.operation(
    OperationDescriptor(
        SERVICE,
        "security_group_rule",
        "delete",
        "Delete security group rule",
        "Removes a rule from a security group.",
        Risk.HIGH,
        RuleRef,
        _delete_rule,
        target=_rule_target,
        consequences=(
            "Traffic allowed only by this rule is blocked immediately on every port "
            "using the group.",
        ),
    )
)


# --------------------------------------------------------------------------- quotas


def network_quota(ctx: ExecutionContext, project_id: str) -> dict[str, Any]:
    quota = ctx.conn.network.get_quota(project_id, details=True)
    raw = quota.to_dict(computed=False)
    keys = (
        "networks",
        "subnets",
        "ports",
        "routers",
        "floating_ips",
        "security_groups",
        "security_group_rules",
    )
    return {k: raw.get(k) for k in keys if raw.get(k) is not None}
