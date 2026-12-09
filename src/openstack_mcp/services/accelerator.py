"""Cyborg (accelerator) adapter: read-only devices, deployables, device profiles and requests."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from openstack_mcp.services.base import REGISTRY, ResourceDescriptor, SdkModel

if TYPE_CHECKING:
    from openstack.accelerator.v2._proxy import Proxy as CyborgProxy

    from openstack_mcp.core.execution import ExecutionContext

SERVICE = "accelerator"


def _cyborg(ctx: ExecutionContext) -> CyborgProxy:
    return ctx.conn.accelerator


class Device(SdkModel):
    id: str
    name: str | None = None
    type: str | None = None
    vendor: str | None = None
    model: str | None = None
    hostname: str | None = None
    status: str | None = None


class Deployable(SdkModel):
    id: str
    name: str | None = None
    device_id: str | None = None
    num_accelerators: int | None = None


class DeviceProfile(SdkModel):
    id: str
    name: str | None = None
    description: str | None = None
    groups: list[dict[str, Any]] | None = None


class AcceleratorRequest(SdkModel):
    id: str
    state: str | None = None
    device_profile_name: str | None = None
    hostname: str | None = None
    instance_uuid: str | None = None
    attach_handle_type: str | None = None


for _name, _desc, _model, _list, _get, _role in (
    (
        "device",
        "Accelerator devices (GPU, FPGA, ...) found on hosts.",
        Device,
        "devices",
        "get_device",
        "admin",
    ),
    (
        "deployable",
        "Deployables (programmable parts of devices).",
        Deployable,
        "deployables",
        "get_deployable",
        "admin",
    ),
    (
        "device_profile",
        "Device profiles that flavors request.",
        DeviceProfile,
        "device_profiles",
        "get_device_profile",
        "reader",
    ),
    (
        "accelerator_request",
        "Accelerator requests (ARQs) bound to instances.",
        AcceleratorRequest,
        "accelerator_requests",
        "get_accelerator_request",
        "reader",
    ),
):
    REGISTRY.resource(
        ResourceDescriptor(
            SERVICE,
            _name,
            _desc,
            _model,
            list_fn=(lambda m: lambda ctx, q, p: getattr(_cyborg(ctx), m)(**q))(_list),
            get_fn=(lambda m: lambda ctx, i, p: getattr(_cyborg(ctx), m)(i))(_get),
            typical_role=_role,
        )
    )
