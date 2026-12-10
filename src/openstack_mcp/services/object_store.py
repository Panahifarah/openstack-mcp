"""Swift (object storage) adapter: containers and object metadata.

The Swift account is the project, so every call stays in scope by construction. Object content
is never read or written here, and nothing changes ACLs, temp URL keys or account metadata:
each of those can make data public.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Annotated, Any, ClassVar

from pydantic import Field, field_validator

from openstack_mcp.security.policy import Risk
from openstack_mcp.services.base import (
    REGISTRY,
    ActionResult,
    Args,
    OperationDescriptor,
    ResourceDescriptor,
    SdkModel,
    done,
)

if TYPE_CHECKING:
    from openstack.object_store.v1._proxy import Proxy as SwiftProxy

    from openstack_mcp.core.execution import ExecutionContext
    from openstack_mcp.tools.spec import Target

SERVICE = "object-store"

ContainerName = Annotated[
    str,
    Field(
        min_length=1,
        max_length=256,
        pattern=r"^[^/?#%\x00-\x1f]+$",
        description="Container name.",
    ),
]


def _object_name(value: str) -> str:
    """Object names may contain "/", but no URL-significant or path-normalized parts."""
    if value.startswith("/") or any(seg in (".", "..") for seg in value.split("/")):
        raise ValueError("object names must not start with / or contain . or .. segments")
    return value


ObjectName = Annotated[
    str,
    Field(
        min_length=1,
        max_length=1024,
        pattern=r"^[^?#%\x00-\x1f]+$",
        description='Object name; "/" is allowed and is part of the name.',
    ),
]


def _swift(ctx: ExecutionContext) -> SwiftProxy:
    return ctx.conn.object_store


class Container(SdkModel):
    name: str
    object_count: int | None = None
    bytes_used: int | None = None
    storage_policy: str | None = None
    read_acl: str | None = Field(
        default=None, description='Read ACL; ".r:*" means anyone can read objects.'
    )
    write_acl: str | None = None
    versions_location: str | None = None
    history_location: str | None = None
    sdk_names: ClassVar[dict[str, str]] = {"read_acl": "read_ACL", "write_acl": "write_ACL"}

    @classmethod
    def from_sdk(cls, obj: Any) -> Any:
        model = super().from_sdk(obj)
        # Listings report count/bytes; HEAD reports object_count/bytes_used.
        if model.object_count is None:
            model.object_count = getattr(obj, "count", None)
        if model.bytes_used is None:
            model.bytes_used = getattr(obj, "bytes", None)
        return model


class SwiftObject(SdkModel):
    name: str
    size: int | None = None
    content_type: str | None = None
    etag: str | None = None
    last_modified: str | None = None
    subdir: str | None = Field(default=None, description="Set for a pseudo-folder (delimiter).")

    @classmethod
    def from_sdk(cls, obj: Any) -> Any:
        raw = obj
        if hasattr(obj, "to_dict") and getattr(obj, "name", None) is None:
            # After a HEAD the SDK keeps the object name only as its id.
            raw = {**obj.to_dict(computed=False), "name": getattr(obj, "id", None)}
        model = super().from_sdk(raw)
        # Listings fill the body names; HEAD fills the header names.
        size = getattr(obj, "_bytes", None)
        model.size = size if size is not None else _int(getattr(obj, "content_length", None))
        model.content_type = getattr(obj, "_content_type", None) or getattr(
            obj, "content_type", None
        )
        model.etag = getattr(obj, "_hash", None) or getattr(obj, "etag", None)
        model.last_modified = getattr(obj, "_last_modified", None) or getattr(
            obj, "last_modified_at", None
        )
        return model


def _int(value: Any) -> int | None:
    try:
        return int(value) if value is not None else None
    except (TypeError, ValueError):
        return None


class ContainerFilters(Args):
    prefix: str | None = Field(default=None, max_length=256, pattern=r"^[^?#%\x00-\x1f]*$")


class ObjectFilters(Args):
    prefix: str | None = Field(default=None, max_length=1024, pattern=r"^[^?#%\x00-\x1f]*$")
    delimiter: str | None = Field(
        default=None, min_length=1, max_length=1, description='"/" lists one folder level.'
    )


REGISTRY.resource(
    ResourceDescriptor(
        SERVICE,
        "container",
        "Containers of the project's account.",
        Container,
        list_fn=lambda ctx, q, p: _swift(ctx).containers(**q),
        get_fn=lambda ctx, i, p: _swift(ctx).get_container_metadata(i),
        filters=ContainerFilters,
        marker_supported=True,
    )
)
REGISTRY.resource(
    ResourceDescriptor(
        SERVICE,
        "object",
        "Objects of one container (metadata only, never content).",
        SwiftObject,
        list_fn=lambda ctx, q, p: _swift(ctx).objects(p or "", **q),
        get_fn=lambda ctx, i, p: _swift(ctx).get_object_metadata(i, p or ""),
        filters=ObjectFilters,
        marker_supported=True,
        parent="container",
    )
)


class ContainerRef(Args):
    container: ContainerName


class ObjectRef(ContainerRef):
    object: ObjectName

    @field_validator("object")
    @classmethod
    def _safe(cls, v: str) -> str:
        return _object_name(v)


def _container_target(ctx: ExecutionContext, p: ContainerRef) -> Target:
    from openstack_mcp.tools.spec import Target

    c = _swift(ctx).get_container_metadata(p.container)
    return Target(type="object-store.container", id=c.name, name=c.name)


def _object_target(ctx: ExecutionContext, p: ObjectRef) -> Target:
    from openstack_mcp.tools.spec import Target

    _swift(ctx).get_object_metadata(p.object, p.container)
    return Target(type="object-store.object", id=f"{p.container}/{p.object}", name=p.object)


def _container_deps(ctx: ExecutionContext, p: ContainerRef) -> list[str]:
    c = Container.from_sdk(_swift(ctx).get_container_metadata(p.container))
    deps = [f"{c.object_count} object(s), {c.bytes_used} bytes"]
    if c.object_count:
        deps.append("Swift refuses to delete a container that still has objects")
    return deps


def _create_container(ctx: ExecutionContext, p: ContainerRef) -> ActionResult:
    c = _swift(ctx).create_container(name=p.container)
    return done("object-store.container.create", "object-store.container", c, rid=p.container)


def _delete_container(ctx: ExecutionContext, p: ContainerRef) -> ActionResult:
    _swift(ctx).delete_container(p.container, ignore_missing=False)
    return done("object-store.container.delete", "object-store.container", rid=p.container)


def _delete_object(ctx: ExecutionContext, p: ObjectRef) -> ActionResult:
    _swift(ctx).delete_object(p.object, ignore_missing=False, container=p.container)
    return done(
        "object-store.object.delete", "object-store.object", rid=f"{p.container}/{p.object}"
    )


REGISTRY.operation(
    OperationDescriptor(
        SERVICE,
        "container",
        "create",
        "Create container",
        "Creates a private container. Creating an existing one changes nothing.",
        Risk.LOW,
        ContainerRef,
        _create_container,
        idempotent=True,
    )
)
REGISTRY.operation(
    OperationDescriptor(
        SERVICE,
        "container",
        "delete",
        "Delete container",
        "Deletes an empty container.",
        Risk.HIGH,
        ContainerRef,
        _delete_container,
        target=_container_target,
        dependencies=_container_deps,
        consequences=("The container and its ACLs and metadata are deleted.",),
    )
)
REGISTRY.operation(
    OperationDescriptor(
        SERVICE,
        "object",
        "delete",
        "Delete object",
        "Deletes one object.",
        Risk.HIGH,
        ObjectRef,
        _delete_object,
        target=_object_target,
        consequences=("The object is deleted permanently unless the container keeps versions.",),
    )
)
