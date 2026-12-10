"""Ironic (bare metal) adapter: nodes and ports, power and maintenance.

``driver_info`` holds BMC credentials, ``instance_info`` config drives and image details, and
``driver_internal_info`` and ``extra`` deployment internals. None of them is requested from Ironic:
every node read asks only for the allowlisted fields. Provisioning actions are not offered:
``provide`` can start automated cleaning, which erases disks, and ``deleted`` tears down the
instance. Ironic's default policy is admin, or project owner or lessee for their own nodes.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Literal

from pydantic import Field

from openstack_mcp.core.errors import ErrorCategory, ToolError
from openstack_mcp.security.policy import Risk
from openstack_mcp.services.base import (
    REGISTRY,
    ActionResult,
    Args,
    OperationDescriptor,
    ResourceDescriptor,
    SdkModel,
    poll,
    wait_seconds,
)

if TYPE_CHECKING:
    from openstack.baremetal.v1._proxy import Proxy as IronicProxy

    from openstack_mcp.core.execution import ExecutionContext
    from openstack_mcp.tools.spec import Target

SERVICE = "baremetal"


def _ironic(ctx: ExecutionContext) -> IronicProxy:
    return ctx.conn.baremetal


class Node(SdkModel):
    id: str
    name: str | None = None
    power_state: str | None = None
    target_power_state: str | None = None
    provision_state: str | None = None
    target_provision_state: str | None = None
    is_maintenance: bool | None = None
    maintenance_reason: str | None = None
    fault: str | None = None
    last_error: str | None = None
    instance_id: str | None = None
    resource_class: str | None = None
    conductor_group: str | None = None
    owner: str | None = None
    lessee: str | None = None
    is_protected: bool | None = None
    is_retired: bool | None = None
    traits: list[str] | None = None
    updated_at: str | None = None


class BaremetalPort(SdkModel):
    id: str
    address: str | None = Field(default=None, description="MAC address.")
    node_id: str | None = None
    port_group_id: str | None = None
    physical_network: str | None = None
    is_pxe_enabled: bool | None = None


def _api_fields(model: type[SdkModel], resource: Any) -> list[str]:
    """Ironic's field names for the model's attributes (``id`` is ``uuid`` on the wire)."""
    names = []
    for attr in model.model_fields:
        field = getattr(resource, attr, None)
        names.append(getattr(field, "name", attr))
    return names


def _node_fields() -> list[str]:
    from openstack.baremetal.v1.node import Node as SdkNode

    return _api_fields(Node, SdkNode)


def _port_fields() -> list[str]:
    from openstack.baremetal.v1.port import Port as SdkPort

    return _api_fields(BaremetalPort, SdkPort)


class NodeFilters(Args):
    provision_state: str | None = Field(default=None, max_length=32)
    is_maintenance: bool | None = None
    associated: bool | None = Field(default=None, description="Has an instance.")
    resource_class: str | None = Field(default=None, max_length=80)
    conductor_group: str | None = Field(default=None, max_length=255)
    fault: str | None = Field(default=None, max_length=64)


class PortFilters(Args):
    node_id: str | None = Field(default=None, max_length=64)
    address: str | None = Field(default=None, max_length=32)


def _get_node(ctx: ExecutionContext, ident: str) -> Any:
    return _ironic(ctx).get_node(ident, fields=list(Node.model_fields))


REGISTRY.resource(
    ResourceDescriptor(
        SERVICE,
        "node",
        "Bare metal nodes: power, provision and maintenance state. No credentials or "
        "instance data.",
        Node,
        list_fn=lambda ctx, q, p: _ironic(ctx).nodes(fields=_node_fields(), **q),
        get_fn=lambda ctx, i, p: _get_node(ctx, i),
        filters=NodeFilters,
        marker_supported=True,
        typical_role="admin",
    )
)
REGISTRY.resource(
    ResourceDescriptor(
        SERVICE,
        "port",
        "Bare metal ports (NIC MAC addresses) of nodes.",
        BaremetalPort,
        list_fn=lambda ctx, q, p: _ironic(ctx).ports(fields=_port_fields(), **q),
        get_fn=lambda ctx, i, p: _ironic(ctx).get_port(i, fields=list(BaremetalPort.model_fields)),
        filters=PortFilters,
        marker_supported=True,
        typical_role="admin",
    )
)


class NodeRef(Args):
    node_id: str = Field(
        min_length=1,
        max_length=255,
        pattern=r"^[A-Za-z0-9][A-Za-z0-9_.:~-]*$",
        description="UUID or name.",
    )


def _node_target(ctx: ExecutionContext, p: NodeRef) -> Target:
    from openstack_mcp.tools.spec import Target

    node = _get_node(ctx, p.node_id)
    return Target(type="baremetal.node", id=node.id, name=node.name or None)


def _node_deps(ctx: ExecutionContext, p: NodeRef) -> list[str]:
    node = _get_node(ctx, p.node_id)
    deps = [
        f"power: {node.power_state}, provision: {node.provision_state}, "
        f"maintenance: {bool(node.is_maintenance)}"
    ]
    if node.instance_id:
        deps.insert(0, f"WARNING: instance {node.instance_id} runs on this node")
    if node.is_protected:
        deps.append("the node is protected")
    return deps


class PowerArgs(NodeRef):
    target: Literal["power on", "power off", "rebooting", "soft power off", "soft rebooting"]
    wait: bool = Field(default=False, description="Poll until the power state is reached.")


_EXPECTED = {
    "power on": "power on",
    "power off": "power off",
    "soft power off": "power off",
    "rebooting": "power on",
    "soft rebooting": "power on",
}


def _power(ctx: ExecutionContext, p: PowerArgs) -> ActionResult:
    node = _get_node(ctx, p.node_id)
    _ironic(ctx).set_node_power_state(node.id, p.target)
    final, state = False, p.target
    if p.wait:
        node, final = poll(
            lambda: _get_node(ctx, node.id),
            lambda n: n.target_power_state is None and n.power_state == _EXPECTED[p.target],
            lambda n: bool(n.last_error) and n.target_power_state is None,
            wait_seconds(ctx),
        )
        if not final and node.last_error and node.target_power_state is None:
            raise ToolError(
                ErrorCategory.CONFLICT,
                f"Ironic reported an error: {node.last_error}",
                details={"node_id": node.id},
            )
        state = node.power_state
        if not final:
            ctx.warn("Timed out waiting; the power change may still finish.")
    if not final:
        ctx.accepted()
    return ActionResult(
        operation="baremetal.node.set_power_state",
        resource_type="baremetal.node",
        resource_id=node.id,
        resource_name=node.name,
        state=state,
        final=final,
    )


class MaintenanceArgs(NodeRef):
    reason: str | None = Field(default=None, max_length=255)


def _maintenance_action(
    ctx: ExecutionContext, node_id: str, verb: str, body: dict[str, Any] | None = None
) -> Any:
    """Change maintenance mode, then re-read the node with the field allowlist.

    openstacksdk's set_node_maintenance and unset_node_maintenance re-read the node without a
    field list afterwards, which would fetch ``driver_info`` (BMC credentials) and
    ``instance_info``. The SDK's own request helper is used without that re-read.
    """
    from openstack.baremetal.v1.node import Node as SdkNode

    proxy = _ironic(ctx)
    proxy._get_resource(SdkNode, node_id)._do_maintenance_action(proxy, verb, body)
    return _get_node(ctx, node_id)


def _maintenance_on(ctx: ExecutionContext, p: MaintenanceArgs) -> ActionResult:
    node = _maintenance_action(ctx, p.node_id, "put", {"reason": p.reason})
    return ActionResult(
        operation="baremetal.node.set_maintenance",
        resource_type="baremetal.node",
        resource_id=node.id,
        resource_name=node.name,
        state="maintenance",
        final=True,
    )


def _maintenance_off(ctx: ExecutionContext, p: NodeRef) -> ActionResult:
    node = _maintenance_action(ctx, p.node_id, "delete")
    return ActionResult(
        operation="baremetal.node.unset_maintenance",
        resource_type="baremetal.node",
        resource_id=node.id,
        resource_name=node.name,
        state="active" if not node.is_maintenance else "maintenance",
        final=True,
    )


def _power_risk_note() -> tuple[str, ...]:
    return (
        "Powering off or rebooting interrupts the workload on the node; a hard power off can "
        "lose unwritten data.",
    )


for _op in (
    OperationDescriptor(
        SERVICE,
        "node",
        "set_power_state",
        "Set node power state",
        "Powers a node on, off or reboots it through its BMC.",
        Risk.HIGH,
        PowerArgs,
        _power,
        target=_node_target,
        dependencies=_node_deps,
        consequences=_power_risk_note(),
        typical_role="admin",
    ),
    OperationDescriptor(
        SERVICE,
        "node",
        "set_maintenance",
        "Set node maintenance",
        "Puts a node in maintenance: Ironic stops managing its power and the scheduler skips it.",
        Risk.MEDIUM,
        MaintenanceArgs,
        _maintenance_on,
        target=_node_target,
        dependencies=_node_deps,
        consequences=("No new instances are scheduled on the node; power sync stops.",),
        typical_role="admin",
    ),
    OperationDescriptor(
        SERVICE,
        "node",
        "unset_maintenance",
        "Unset node maintenance",
        "Takes a node out of maintenance.",
        Risk.MEDIUM,
        NodeRef,
        _maintenance_off,
        target=_node_target,
        dependencies=_node_deps,
        consequences=("The node becomes schedulable again if it is available.",),
        typical_role="admin",
    ),
):
    REGISTRY.operation(_op)
