"""Octavia (load balancer) adapter.

Octavia's default policy shows an admin every project's load balancers, so listings are pinned
to the call's project. While a load balancer is changing (``PENDING_*``) Octavia refuses further
changes to it or its children with 409; ``wait=true`` polls until it is ``ACTIVE`` again.
"""

from __future__ import annotations

import ipaddress
from typing import TYPE_CHECKING, Any, Literal

from pydantic import Field, field_validator, model_validator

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
    ensure_owned,
    own_project,
    owned_target,
    poll,
    poll_gone,
    wait_seconds,
)

if TYPE_CHECKING:
    from openstack.load_balancer.v2._proxy import Proxy as OctaviaProxy

    from openstack_mcp.core.execution import ExecutionContext
    from openstack_mcp.tools.spec import Target

SERVICE = "load-balancer"
KIND = "load-balancer"


def _ids(items: Any) -> list[str]:
    return [str(i.get("id")) for i in (items or []) if isinstance(i, dict) and i.get("id")]


class LoadBalancer(SdkModel):
    id: str
    name: str | None = None
    description: str | None = None
    provisioning_status: str | None = None
    operating_status: str | None = None
    vip_address: str | None = None
    vip_subnet_id: str | None = None
    vip_network_id: str | None = None
    vip_port_id: str | None = None
    provider: str | None = None
    flavor_id: str | None = None
    availability_zone: str | None = None
    is_admin_state_up: bool | None = None
    listener_ids: list[str] = Field(default_factory=list)
    pool_ids: list[str] = Field(default_factory=list)
    project_id: str | None = None
    tags: list[str] = Field(default_factory=list)
    created_at: str | None = None
    updated_at: str | None = None

    @classmethod
    def from_sdk(cls, obj: Any) -> Any:
        model = super().from_sdk(obj)
        model.listener_ids = _ids(getattr(obj, "listeners", None))
        model.pool_ids = _ids(getattr(obj, "pools", None))
        return model


class Listener(SdkModel):
    id: str
    name: str | None = None
    protocol: str | None = None
    protocol_port: int | None = None
    load_balancer_id: str | None = None
    default_pool_id: str | None = None
    connection_limit: int | None = None
    allowed_cidrs: list[str] | None = None
    provisioning_status: str | None = None
    operating_status: str | None = None
    is_admin_state_up: bool | None = None
    project_id: str | None = None


class Pool(SdkModel):
    id: str
    name: str | None = None
    protocol: str | None = None
    lb_algorithm: str | None = None
    loadbalancer_ids: list[str] = Field(default_factory=list)
    listener_ids: list[str] = Field(default_factory=list)
    health_monitor_id: str | None = None
    session_persistence: dict[str, Any] | None = None
    provisioning_status: str | None = None
    operating_status: str | None = None
    project_id: str | None = None

    @classmethod
    def from_sdk(cls, obj: Any) -> Any:
        model = super().from_sdk(obj)
        model.loadbalancer_ids = _ids(getattr(obj, "loadbalancers", None))
        model.listener_ids = _ids(getattr(obj, "listeners", None))
        return model


class Member(SdkModel):
    id: str
    name: str | None = None
    address: str | None = None
    protocol_port: int | None = None
    subnet_id: str | None = None
    weight: int | None = None
    backup: bool | None = None
    provisioning_status: str | None = None
    operating_status: str | None = None
    project_id: str | None = None


class HealthMonitor(SdkModel):
    id: str
    name: str | None = None
    type: str | None = None
    delay: int | None = None
    timeout: int | None = None
    max_retries: int | None = None
    max_retries_down: int | None = None
    http_method: str | None = None
    url_path: str | None = None
    expected_codes: str | None = None
    provisioning_status: str | None = None
    operating_status: str | None = None
    project_id: str | None = None


class StatusFilters(Args):
    name: str | None = Field(default=None, max_length=255)
    provisioning_status: str | None = Field(default=None, max_length=32)
    operating_status: str | None = Field(default=None, max_length=32)


class ListenerFilters(StatusFilters):
    load_balancer_id: Uuid | None = None
    protocol: str | None = Field(default=None, max_length=32)


class PoolFilters(StatusFilters):
    loadbalancer_id: Uuid | None = None


class MonitorFilters(StatusFilters):
    pool_id: Uuid | None = None


def _octavia(ctx: ExecutionContext) -> OctaviaProxy:
    return ctx.conn.load_balancer


def _lister(method: str) -> Any:
    return lambda ctx, q, p: getattr(_octavia(ctx), method)(**own_project(ctx, q))


def _getter(method: str) -> Any:
    return lambda ctx, i, p: getattr(_octavia(ctx), method)(i)


for _name, _desc, _model, _filters, _list, _get in (
    (
        "load_balancer",
        "Load balancers of the project.",
        LoadBalancer,
        StatusFilters,
        "load_balancers",
        "get_load_balancer",
    ),
    (
        "listener",
        "Listeners (protocol and port) of the project's load balancers.",
        Listener,
        ListenerFilters,
        "listeners",
        "get_listener",
    ),
    (
        "pool",
        "Back-end pools of the project's load balancers.",
        Pool,
        PoolFilters,
        "pools",
        "get_pool",
    ),
    (
        "health_monitor",
        "Health monitors of the project's pools.",
        HealthMonitor,
        MonitorFilters,
        "health_monitors",
        "get_health_monitor",
    ),
):
    REGISTRY.resource(
        ResourceDescriptor(
            SERVICE,
            _name,
            _desc,
            _model,
            list_fn=_lister(_list),
            get_fn=_getter(_get),
            filters=_filters,
            marker_supported=True,
            owner_attr="project_id",
        )
    )


class MemberFilters(Args):
    name: str | None = Field(default=None, max_length=255)
    address: str | None = Field(default=None, max_length=64)


def _owned_pool(ctx: ExecutionContext, pool_id: str) -> Any:
    pool = _octavia(ctx).get_pool(pool_id)
    ensure_owned(ctx, pool, "project_id", "pool")
    return pool


REGISTRY.resource(
    ResourceDescriptor(
        SERVICE,
        "member",
        "Members (back-end addresses) of one pool.",
        Member,
        list_fn=lambda ctx, q, p: _octavia(ctx).members(_owned_pool(ctx, p or "").id, **q),
        get_fn=lambda ctx, i, p: _octavia(ctx).get_member(i, _owned_pool(ctx, p or "").id),
        filters=MemberFilters,
        marker_supported=True,
        owner_attr="project_id",
        parent="pool_id",
    )
)


# --------------------------------------------------------------------------- waiting


def _settle(
    ctx: ExecutionContext, op: str, rtype: str, obj: Any, lb_id: str | None, wait: bool
) -> ActionResult:
    """Report a child change; with ``wait``, poll its load balancer back to ACTIVE."""
    final = False
    state = getattr(obj, "provisioning_status", None)
    if wait and lb_id:
        lb, final = poll(
            lambda: _octavia(ctx).get_load_balancer(lb_id),
            lambda v: v.provisioning_status == "ACTIVE",
            lambda v: v.provisioning_status == "ERROR",
            wait_seconds(ctx),
        )
        if lb.provisioning_status == "ERROR":
            raise ToolError(
                ErrorCategory.CONFLICT,
                "The load balancer went to ERROR.",
                details={"load_balancer_id": lb_id},
            )
        if not final:
            ctx.warn("Timed out waiting; the change may still finish.")
        state = "ACTIVE" if final else lb.provisioning_status
    if not final:
        ctx.accepted()
    return ActionResult(
        operation=op,
        resource_type=rtype,
        resource_id=str(getattr(obj, "id", "") or "") or None,
        resource_name=getattr(obj, "name", None) or None,
        state=state,
        final=final,
        detail={"load_balancer_id": lb_id} if lb_id else {},
    )


def _lb_of_pool(pool: Any) -> str | None:
    ids = _ids(getattr(pool, "loadbalancers", None))
    return ids[0] if ids else None


class Wait(Args):
    wait: bool = Field(
        default=False,
        description="Poll until the load balancer is ACTIVE again, within the wait timeout.",
    )


# --------------------------------------------------------------------------- load balancer


class CreateLoadBalancerArgs(Wait):
    name: str | None = Field(default=None, max_length=255)
    description: str | None = Field(default=None, max_length=255)
    vip_subnet_id: Uuid | None = None
    vip_network_id: Uuid | None = None
    vip_address: str | None = Field(default=None, max_length=64)
    flavor_id: Uuid | None = None
    availability_zone: str | None = Field(default=None, max_length=255)

    @field_validator("vip_address")
    @classmethod
    def _ip(cls, v: str | None) -> str | None:
        if v is not None:
            ipaddress.ip_address(v)
        return v

    @model_validator(mode="after")
    def _vip(self) -> CreateLoadBalancerArgs:
        if not (self.vip_subnet_id or self.vip_network_id):
            raise ValueError("give vip_subnet_id or vip_network_id")
        return self


def _check_vip(ctx: ExecutionContext, p: CreateLoadBalancerArgs) -> Target:
    """The VIP may sit on the project's own network or on a shared or external one."""
    from openstack_mcp.tools.spec import Target

    network_id = p.vip_network_id
    if p.vip_subnet_id:
        subnet_network = ctx.conn.network.get_subnet(p.vip_subnet_id).network_id
        if network_id and network_id != subnet_network:
            raise ToolError(
                ErrorCategory.INVALID_ARGUMENT,
                "vip_subnet_id is not on vip_network_id; give one of them.",
            )
        network_id = subnet_network
    network = _usable_network(ctx, network_id or "")
    return Target(type="network.network", id=network.id, name=network.name or None)


def _usable_network(ctx: ExecutionContext, network_id: str) -> Any:
    """The project's own network, or a shared or external one."""
    network = ctx.conn.network.get_network(network_id)
    if not (network.is_shared or network.is_router_external):
        ensure_owned(ctx, network, "project_id", "network")
    return network


def _create_lb(ctx: ExecutionContext, p: CreateLoadBalancerArgs) -> ActionResult:
    attrs = p.model_dump(exclude_none=True, exclude={"wait"})
    lb = _octavia(ctx).create_load_balancer(**attrs)
    ctx.targets.append(lb.id)
    return _settle(
        ctx, "load-balancer.load_balancer.create", f"{KIND}.load_balancer", lb, lb.id, p.wait
    )


class LoadBalancerRef(Args):
    load_balancer_id: Uuid


class DeleteLoadBalancerArgs(LoadBalancerRef):
    cascade: bool = Field(
        default=False,
        description="Also delete its listeners, pools, members and monitors. Without it, "
        "Octavia refuses a load balancer that still has children.",
    )
    wait: bool = Field(default=False, description="Poll until it is gone, within the wait timeout.")


_lb_target = owned_target(
    f"{KIND}.load_balancer",
    lambda c, i: _octavia(c).get_load_balancer(i),
    "load_balancer_id",
)


def _lb_deps(ctx: ExecutionContext, p: Any) -> list[str]:
    lb = _octavia(ctx).get_load_balancer(p.load_balancer_id)
    deps = [
        f"provisioning status: {lb.provisioning_status}",
        f"VIP {lb.vip_address}",
        f"{len(_ids(lb.listeners))} listener(s), {len(_ids(lb.pools))} pool(s)",
    ]
    if lb.vip_port_id:
        try:
            fips = count_upto(ctx.conn.network.ips(port_id=lb.vip_port_id))
        except Exception:  # noqa: BLE001  # Neutron unreadable: say so, do not guess
            fips = "unknown"
        if fips != "0":
            deps.append(f"{fips} floating IP(s) point at the VIP and stop working")
    if getattr(p, "cascade", False) and (lb.listeners or lb.pools):
        deps.append("cascade: every listener, pool, member and monitor is deleted with it")
    return deps


def _delete_lb(ctx: ExecutionContext, p: DeleteLoadBalancerArgs) -> ActionResult:
    octavia = _octavia(ctx)
    octavia.delete_load_balancer(p.load_balancer_id, ignore_missing=False, cascade=p.cascade)
    gone = p.wait and poll_gone(
        lambda: octavia.get_load_balancer(p.load_balancer_id), wait_seconds(ctx)
    )
    if p.wait and not gone:
        ctx.warn("Timed out waiting; the deletion may still finish.")
    if not gone:
        ctx.accepted()
    return ActionResult(
        operation="load-balancer.load_balancer.delete",
        resource_type=f"{KIND}.load_balancer",
        resource_id=p.load_balancer_id,
        state="DELETED" if gone else "PENDING_DELETE",
        final=bool(gone),
    )


REGISTRY.operation(
    OperationDescriptor(
        SERVICE,
        "load_balancer",
        "create",
        "Create load balancer",
        "Creates a load balancer with a VIP on a subnet or network. It starts as PENDING_CREATE.",
        Risk.MEDIUM,
        CreateLoadBalancerArgs,
        _create_lb,
        target=_check_vip,
        consequences=(
            "Creates a load balancer (with amphora VMs on the default provider) that consumes "
            "quota.",
        ),
    )
)
REGISTRY.operation(
    OperationDescriptor(
        SERVICE,
        "load_balancer",
        "delete",
        "Delete load balancer",
        "Deletes a load balancer, and with cascade=true everything under it.",
        Risk.HIGH,
        DeleteLoadBalancerArgs,
        _delete_lb,
        target=_lb_target,
        dependencies=_lb_deps,
        consequences=("Traffic to the VIP stops.",),
    )
)


# --------------------------------------------------------------------------- listener

Protocol = Literal["HTTP", "HTTPS", "TCP", "UDP", "SCTP", "TERMINATED_HTTPS", "PROMETHEUS"]


class CreateListenerArgs(LoadBalancerRef, Wait):
    protocol: Protocol
    protocol_port: int = Field(ge=1, le=65535)
    name: str | None = Field(default=None, max_length=255)
    default_pool_id: Uuid | None = None
    connection_limit: int | None = Field(default=None, ge=-1)
    allowed_cidrs: list[str] | None = Field(
        default=None, max_length=100, description="Source CIDRs allowed; omit for any."
    )

    @field_validator("allowed_cidrs")
    @classmethod
    def _cidrs(cls, v: list[str] | None) -> list[str] | None:
        for cidr in v or []:
            ipaddress.ip_network(cidr, strict=False)
        return v


def _create_listener(ctx: ExecutionContext, p: CreateListenerArgs) -> ActionResult:
    if p.default_pool_id:
        _owned_pool(ctx, p.default_pool_id)
    attrs = p.model_dump(exclude_none=True, exclude={"wait"})
    listener = _octavia(ctx).create_listener(**attrs)
    ctx.targets.append(listener.id)
    return _settle(
        ctx,
        "load-balancer.listener.create",
        f"{KIND}.listener",
        listener,
        p.load_balancer_id,
        p.wait,
    )


class ListenerRef(Wait):
    listener_id: Uuid


def _delete_listener(ctx: ExecutionContext, p: ListenerRef) -> ActionResult:
    listener = _octavia(ctx).get_listener(p.listener_id)
    lb_ids = _ids(listener.load_balancers)
    _octavia(ctx).delete_listener(p.listener_id, ignore_missing=False)
    return _settle(
        ctx,
        "load-balancer.listener.delete",
        f"{KIND}.listener",
        listener,
        lb_ids[0] if lb_ids else None,
        p.wait,
    )


def _listener_deps(ctx: ExecutionContext, p: ListenerRef) -> list[str]:
    listener = _octavia(ctx).get_listener(p.listener_id)
    deps = [f"{listener.protocol} port {listener.protocol_port}"]
    if listener.default_pool_id:
        deps.append(
            f"default pool {listener.default_pool_id} is kept but no longer receives "
            "traffic from this listener"
        )
    return deps


REGISTRY.operation(
    OperationDescriptor(
        SERVICE,
        "listener",
        "create",
        "Create listener",
        "Opens a protocol and port on a load balancer's VIP.",
        Risk.HIGH,
        CreateListenerArgs,
        _create_listener,
        target=_lb_target,
        consequences=(
            "Exposes the port on the VIP; with a floating IP or a public VIP, to the internet.",
        ),
    )
)
REGISTRY.operation(
    OperationDescriptor(
        SERVICE,
        "listener",
        "delete",
        "Delete listener",
        "Deletes a listener.",
        Risk.HIGH,
        ListenerRef,
        _delete_listener,
        target=owned_target(
            f"{KIND}.listener", lambda c, i: _octavia(c).get_listener(i), "listener_id"
        ),
        dependencies=_listener_deps,
        consequences=("Traffic to this port stops.",),
    )
)


# --------------------------------------------------------------------------- pool


class CreatePoolArgs(Wait):
    protocol: Literal["HTTP", "HTTPS", "PROXY", "PROXYV2", "TCP", "UDP", "SCTP"]
    lb_algorithm: Literal["ROUND_ROBIN", "LEAST_CONNECTIONS", "SOURCE_IP", "SOURCE_IP_PORT"]
    listener_id: Uuid | None = Field(default=None, description="Becomes its default pool.")
    loadbalancer_id: Uuid | None = None
    name: str | None = Field(default=None, max_length=255)

    @model_validator(mode="after")
    def _parent(self) -> CreatePoolArgs:
        if not (self.listener_id or self.loadbalancer_id):
            raise ValueError("give listener_id or loadbalancer_id")
        return self


def _pool_parent(ctx: ExecutionContext, p: CreatePoolArgs) -> Target:
    from openstack_mcp.tools.spec import Target

    if p.loadbalancer_id and p.listener_id:
        lb = _octavia(ctx).get_load_balancer(p.loadbalancer_id)
        ensure_owned(ctx, lb, "project_id", "load balancer")
    if p.listener_id:
        obj = _octavia(ctx).get_listener(p.listener_id)
        ensure_owned(ctx, obj, "project_id", "listener")
        return Target(type=f"{KIND}.listener", id=obj.id, name=obj.name or None)
    lb = _octavia(ctx).get_load_balancer(p.loadbalancer_id or "")
    ensure_owned(ctx, lb, "project_id", "load balancer")
    return Target(type=f"{KIND}.load_balancer", id=lb.id, name=lb.name or None)


def _create_pool(ctx: ExecutionContext, p: CreatePoolArgs) -> ActionResult:
    pool = _octavia(ctx).create_pool(**p.model_dump(exclude_none=True, exclude={"wait"}))
    ctx.targets.append(pool.id)
    lb = p.loadbalancer_id or _lb_of_pool(pool)
    if lb is None and p.listener_id:
        lb_ids = _ids(_octavia(ctx).get_listener(p.listener_id).load_balancers)
        lb = lb_ids[0] if lb_ids else None
    return _settle(ctx, "load-balancer.pool.create", f"{KIND}.pool", pool, lb, p.wait)


class PoolRef(Wait):
    pool_id: Uuid


def _pool_deps(ctx: ExecutionContext, p: PoolRef) -> list[str]:
    members = count_upto(_octavia(ctx).members(p.pool_id))
    return [f"{members} member(s) are deleted with it"]


def _delete_pool(ctx: ExecutionContext, p: PoolRef) -> ActionResult:
    pool = _octavia(ctx).get_pool(p.pool_id)
    _octavia(ctx).delete_pool(p.pool_id, ignore_missing=False)
    return _settle(
        ctx, "load-balancer.pool.delete", f"{KIND}.pool", pool, _lb_of_pool(pool), p.wait
    )


_pool_target = owned_target(f"{KIND}.pool", lambda c, i: _octavia(c).get_pool(i), "pool_id")

REGISTRY.operation(
    OperationDescriptor(
        SERVICE,
        "pool",
        "create",
        "Create pool",
        "Creates a back-end pool for a listener or a load balancer.",
        Risk.MEDIUM,
        CreatePoolArgs,
        _create_pool,
        target=_pool_parent,
        consequences=("With listener_id, the listener sends its traffic to this pool.",),
    )
)
REGISTRY.operation(
    OperationDescriptor(
        SERVICE,
        "pool",
        "delete",
        "Delete pool",
        "Deletes a pool with its members and health monitor.",
        Risk.HIGH,
        PoolRef,
        _delete_pool,
        target=_pool_target,
        dependencies=_pool_deps,
        consequences=("Listeners that use it as default pool stop forwarding traffic.",),
    )
)


# --------------------------------------------------------------------------- member


class CreateMemberArgs(PoolRef):
    address: str = Field(max_length=64, description="IP address of the back-end server.")
    protocol_port: int = Field(ge=1, le=65535)
    subnet_id: Uuid | None = Field(default=None, description="Subnet the address is on.")
    weight: int | None = Field(default=None, ge=0, le=256)
    name: str | None = Field(default=None, max_length=255)
    backup: bool | None = None

    @field_validator("address")
    @classmethod
    def _ip(cls, v: str) -> str:
        ipaddress.ip_address(v)
        return v


def _create_member(ctx: ExecutionContext, p: CreateMemberArgs) -> ActionResult:
    attrs = p.model_dump(exclude_none=True, exclude={"wait", "pool_id"})
    if p.subnet_id:
        _usable_network(ctx, ctx.conn.network.get_subnet(p.subnet_id).network_id)
    pool = _octavia(ctx).get_pool(p.pool_id)
    member = _octavia(ctx).create_member(p.pool_id, **attrs)
    ctx.targets.append(member.id)
    return _settle(
        ctx, "load-balancer.member.create", f"{KIND}.member", member, _lb_of_pool(pool), p.wait
    )


class MemberRef(PoolRef):
    member_id: Uuid


def _member_target(ctx: ExecutionContext, p: MemberRef) -> Target:
    from openstack_mcp.tools.spec import Target

    _owned_pool(ctx, p.pool_id)
    member = _octavia(ctx).get_member(p.member_id, p.pool_id)
    ensure_owned(ctx, member, "project_id", "member")
    label = f"{member.address}:{member.protocol_port}"
    return Target(type=f"{KIND}.member", id=member.id, name=member.name or label)


def _delete_member(ctx: ExecutionContext, p: MemberRef) -> ActionResult:
    pool = _octavia(ctx).get_pool(p.pool_id)
    member = _octavia(ctx).get_member(p.member_id, p.pool_id)
    _octavia(ctx).delete_member(p.member_id, p.pool_id, ignore_missing=False)
    return _settle(
        ctx, "load-balancer.member.delete", f"{KIND}.member", member, _lb_of_pool(pool), p.wait
    )


REGISTRY.operation(
    OperationDescriptor(
        SERVICE,
        "member",
        "create",
        "Add pool member",
        "Adds a back-end address to a pool.",
        Risk.MEDIUM,
        CreateMemberArgs,
        _create_member,
        target=_pool_target,
        consequences=("The pool starts sending traffic to this address once it is healthy.",),
    )
)
REGISTRY.operation(
    OperationDescriptor(
        SERVICE,
        "member",
        "delete",
        "Remove pool member",
        "Removes a back-end address from a pool.",
        Risk.HIGH,
        MemberRef,
        _delete_member,
        target=_member_target,
        consequences=("The pool stops sending traffic to this address.",),
    )
)


# --------------------------------------------------------------------------- health monitor


class CreateMonitorArgs(PoolRef):
    type: Literal["HTTP", "HTTPS", "PING", "TCP", "TLS-HELLO", "UDP-CONNECT", "SCTP"]
    delay: int = Field(ge=1, description="Seconds between checks.")
    timeout: int = Field(ge=1, description="Seconds to wait for a reply.")
    max_retries: int = Field(ge=1, le=10)
    max_retries_down: int | None = Field(default=None, ge=1, le=10)
    http_method: Literal["GET", "HEAD", "POST", "PUT", "DELETE", "OPTIONS", "PATCH"] | None = None
    url_path: str | None = Field(default=None, max_length=255, pattern=r"^/")
    expected_codes: str | None = Field(default=None, pattern=r"^\d{3}([-,]\d{3})*$")
    name: str | None = Field(default=None, max_length=255)


def _create_monitor(ctx: ExecutionContext, p: CreateMonitorArgs) -> ActionResult:
    pool = _octavia(ctx).get_pool(p.pool_id)
    hm = _octavia(ctx).create_health_monitor(**p.model_dump(exclude_none=True, exclude={"wait"}))
    ctx.targets.append(hm.id)
    return _settle(
        ctx,
        "load-balancer.health_monitor.create",
        f"{KIND}.health_monitor",
        hm,
        _lb_of_pool(pool),
        p.wait,
    )


class MonitorRef(Wait):
    health_monitor_id: Uuid


def _delete_monitor(ctx: ExecutionContext, p: MonitorRef) -> ActionResult:
    hm = _octavia(ctx).get_health_monitor(p.health_monitor_id)
    pools = _ids(hm.pools)
    lb = _lb_of_pool(_octavia(ctx).get_pool(pools[0])) if pools else None
    _octavia(ctx).delete_health_monitor(p.health_monitor_id, ignore_missing=False)
    return _settle(
        ctx, "load-balancer.health_monitor.delete", f"{KIND}.health_monitor", hm, lb, p.wait
    )


REGISTRY.operation(
    OperationDescriptor(
        SERVICE,
        "health_monitor",
        "create",
        "Create health monitor",
        "Adds a health check to a pool; failing members stop receiving traffic.",
        Risk.MEDIUM,
        CreateMonitorArgs,
        _create_monitor,
        target=_pool_target,
        consequences=("Members that fail the check are taken out of rotation.",),
    )
)
REGISTRY.operation(
    OperationDescriptor(
        SERVICE,
        "health_monitor",
        "delete",
        "Delete health monitor",
        "Removes a pool's health check.",
        Risk.MEDIUM,
        MonitorRef,
        _delete_monitor,
        target=owned_target(
            f"{KIND}.health_monitor",
            lambda c, i: _octavia(c).get_health_monitor(i),
            "health_monitor_id",
        ),
        consequences=("Unhealthy members keep receiving traffic.",),
    )
)
