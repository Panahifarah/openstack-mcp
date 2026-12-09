"""Zun (application container) adapter over declared REST calls: containers and capsules.

Environment variables, commands, entrypoints, labels and registry references are never returned:
they routinely carry credentials. Zun lists only the token's project unless an admin asks for all
projects, which this adapter never does.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, ClassVar

from pydantic import Field

from openstack_mcp.security.policy import Risk
from openstack_mcp.services import rest
from openstack_mcp.services.base import (
    REGISTRY,
    ActionResult,
    Args,
    OperationDescriptor,
    ResourceDescriptor,
    SdkModel,
    Uuid,
    owned_target,
)

if TYPE_CHECKING:
    from collections.abc import Callable

    from openstack_mcp.core.execution import ExecutionContext

SERVICE = "application-container"
MICROVERSION = "container 1.1"


def _call(method: rest.Method, path: str, key: str | None = None) -> rest.RestCall:
    return rest.RestCall(SERVICE, method, "1", path, key, microversion=MICROVERSION, id_key="uuid")


CONTAINERS = _call("GET", "/containers/", "containers")
CONTAINER = _call("GET", "/containers/{container_id}")
CAPSULES = _call("GET", "/capsules/", "capsules")
CAPSULE = _call("GET", "/capsules/{capsule_id}")


class Container(SdkModel):
    """No environment, command, entrypoint, labels or registry."""

    sdk_names: ClassVar[dict[str, str]] = {"id": "uuid"}
    id: str
    name: str | None = None
    image: str | None = None
    status: str | None = None
    status_reason: str | None = None
    task_state: str | None = None
    cpu: float | None = None
    memory: str | None = None
    host: str | None = None
    project_id: str | None = None


class Capsule(SdkModel):
    """Top-level fields only: member containers carry environments."""

    sdk_names: ClassVar[dict[str, str]] = {"id": "uuid"}
    id: str
    name: str | None = None
    status: str | None = None
    cpu: float | None = None
    memory: str | None = None
    project_id: str | None = None
    created_at: str | None = None


class ContainerFilters(Args):
    name: str | None = Field(default=None, max_length=255)
    status: str | None = Field(default=None, max_length=32)
    image: str | None = Field(default=None, max_length=255)


def _get(ctx: ExecutionContext, container_id: str) -> Any:
    return rest.one(ctx, CONTAINER, {"container_id": container_id})


REGISTRY.resource(
    ResourceDescriptor(
        SERVICE,
        "container",
        "Containers of the project (no environment, command or labels).",
        Container,
        list_fn=lambda ctx, q, p: rest.items(ctx, CONTAINERS, query=q),
        get_fn=lambda ctx, i, p: _get(ctx, i),
        filters=ContainerFilters,
        owner_attr="project_id",
        declared_list=CONTAINERS,
    )
)
REGISTRY.resource(
    ResourceDescriptor(
        SERVICE,
        "capsule",
        "Capsules (groups of containers) of the project.",
        Capsule,
        list_fn=lambda ctx, q, p: rest.items(ctx, CAPSULES),
        get_fn=lambda ctx, i, p: rest.one(ctx, CAPSULE, {"capsule_id": i}),
        owner_attr="project_id",
        declared_list=CAPSULES,
    )
)


class ContainerRef(Args):
    container_id: Uuid


def _action(verb: str, state: str) -> Callable[[ExecutionContext, ContainerRef], ActionResult]:
    call = _call("POST", f"/containers/{{container_id}}/{verb}")

    def run(ctx: ExecutionContext, p: ContainerRef) -> ActionResult:
        rest.request(ctx, call, {"container_id": p.container_id})
        ctx.accepted()
        return ActionResult(
            operation=f"application-container.container.{verb}",
            resource_type="application-container.container",
            resource_id=p.container_id,
            state=state,
            final=False,
        )

    return run


DELETE = _call("DELETE", "/containers/{container_id}")


def _delete(ctx: ExecutionContext, p: ContainerRef) -> ActionResult:
    rest.request(ctx, DELETE, {"container_id": p.container_id})
    ctx.accepted()
    return ActionResult(
        operation="application-container.container.delete",
        resource_type="application-container.container",
        resource_id=p.container_id,
        state="Deleting",
        final=False,
    )


def _status(ctx: ExecutionContext, p: ContainerRef) -> list[str]:
    return [f"status: {getattr(_get(ctx, p.container_id), 'status', None)}"]


_TARGET = owned_target("application-container.container", _get, "container_id")

for _verb, _title, _risk, _desc, _state, _cons in (
    ("start", "Start container", Risk.LOW, "Starts a stopped container.", "Running", ()),
    (
        "stop",
        "Stop container",
        Risk.MEDIUM,
        "Stops a running container.",
        "Stopped",
        ("The container's processes are stopped; its service is unavailable.",),
    ),
):
    REGISTRY.operation(
        OperationDescriptor(
            SERVICE,
            "container",
            _verb,
            _title,
            _desc,
            _risk,
            ContainerRef,
            _action(_verb, _state),
            target=_TARGET,
            dependencies=_status,
            consequences=_cons,
            declared_rest=True,
        )
    )

REGISTRY.operation(
    OperationDescriptor(
        SERVICE,
        "container",
        "delete",
        "Delete container",
        "Deletes a stopped container. Zun refuses running containers; stop it first.",
        Risk.HIGH,
        ContainerRef,
        _delete,
        target=_TARGET,
        dependencies=_status,
        consequences=("The container and its local filesystem are deleted.",),
        declared_rest=True,
    )
)
