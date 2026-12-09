"""Trove (database) adapter: instances, their databases and users, flavors.

User passwords are never returned and users cannot be created here: a password would pass through
the model's context.

Trove lists only the token's project, but returns another project's instance to an admin by ID
(trove db/models.py find_by skips the tenant check for admins). Its owner is the "tenant_id" key,
shown to admins only (instance/views.py); openstacksdk's Instance drops it, so a subclass keeps it
as ``project_id`` for the ownership checks. Member responses carry no owner and need none.
"""

from __future__ import annotations

from functools import cache
from typing import TYPE_CHECKING, Any

from pydantic import Field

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
    owned_target,
)

if TYPE_CHECKING:
    from openstack.database.v1._proxy import Proxy as TroveProxy

    from openstack_mcp.core.execution import ExecutionContext

SERVICE = "database"


def _trove(ctx: ExecutionContext) -> TroveProxy:
    return ctx.conn.database


@cache
def _instance_type() -> Any:
    from openstack import resource
    from openstack.database.v1.instance import Instance

    class OwnedInstance(Instance):
        #: Owning project; Trove includes "tenant_id" for admin callers only.
        project_id = resource.Body("tenant_id")

    return OwnedInstance


def _get_instance(ctx: ExecutionContext, ident: str) -> Any:
    # Proxy.get_instance() is _get(Instance, ...); the subclass only adds the owner key.
    return _trove(ctx)._get(_instance_type(), ident)


def _owned_instance_id(ctx: ExecutionContext, ident: str) -> str:
    ensure_owned(ctx, _get_instance(ctx, ident), "project_id", "database instance")
    return ident


class DbInstance(SdkModel):
    id: str
    name: str | None = None
    status: str | None = None
    datastore: dict[str, Any] | None = None
    flavor_id: str | None = None
    volume_size: int | None = None
    hostname: str | None = None
    created_at: str | None = None
    updated_at: str | None = None

    @classmethod
    def from_sdk(cls, obj: Any) -> Any:
        model = super().from_sdk(obj)
        flavor = getattr(obj, "flavor", None)
        model.flavor_id = flavor.get("id") if isinstance(flavor, dict) else None
        volume = getattr(obj, "volume", None)
        model.volume_size = volume.get("size") if isinstance(volume, dict) else None
        return model


class Database(SdkModel):
    name: str
    character_set: str | None = None
    collate: str | None = None


class DbUser(SdkModel):
    """No ``password``."""

    name: str
    databases: list[str] = Field(default_factory=list)

    @classmethod
    def from_sdk(cls, obj: Any) -> Any:
        dbs = getattr(obj, "databases", None) or []
        names = [d.get("name", "") if isinstance(d, dict) else str(d) for d in dbs]
        return cls(name=str(getattr(obj, "name", "")), databases=names)


class DbFlavor(SdkModel):
    id: str
    name: str | None = None
    ram: int | None = None


REGISTRY.resource(
    ResourceDescriptor(
        SERVICE,
        "instance",
        "Database instances of the project.",
        DbInstance,
        list_fn=lambda ctx, q, p: _trove(ctx)._list(_instance_type(), **q),
        get_fn=lambda ctx, i, p: _get_instance(ctx, i),
        owner_attr="project_id",
        marker_supported=True,
    )
)
REGISTRY.resource(
    ResourceDescriptor(
        SERVICE,
        "database",
        "Databases (schemas) of one instance.",
        Database,
        list_fn=lambda ctx, q, p: _trove(ctx).databases(_owned_instance_id(ctx, p or ""), **q),
        parent="instance_id",
    )
)
REGISTRY.resource(
    ResourceDescriptor(
        SERVICE,
        "user",
        "Database users of one instance. Passwords are never returned.",
        DbUser,
        list_fn=lambda ctx, q, p: _trove(ctx).users(_owned_instance_id(ctx, p or ""), **q),
        parent="instance_id",
    )
)
REGISTRY.resource(
    ResourceDescriptor(
        SERVICE,
        "flavor",
        "Flavors available for database instances.",
        DbFlavor,
        list_fn=lambda ctx, q, p: _trove(ctx).flavors(**q),
        get_fn=lambda ctx, i, p: _trove(ctx).get_flavor(i),
    )
)


class InstanceRef(Args):
    instance_id: Uuid


def _deps(ctx: ExecutionContext, p: InstanceRef) -> list[str]:
    inst = _get_instance(ctx, p.instance_id)
    dbs = count_upto(_trove(ctx).databases(p.instance_id))
    return [f"status: {inst.status}", f"{dbs} database(s) are deleted with it"]


def _delete(ctx: ExecutionContext, p: InstanceRef) -> ActionResult:
    _trove(ctx).delete_instance(p.instance_id, ignore_missing=False)
    ctx.accepted()
    return ActionResult(
        operation="database.instance.delete",
        resource_type="database.instance",
        resource_id=p.instance_id,
        state="SHUTDOWN",
        final=False,
    )


REGISTRY.operation(
    OperationDescriptor(
        SERVICE,
        "instance",
        "delete",
        "Delete database instance",
        "Deletes a database instance with its data. Backups are kept.",
        Risk.HIGH,
        InstanceRef,
        _delete,
        target=owned_target("database.instance", _get_instance, "instance_id"),
        dependencies=_deps,
        consequences=("Every database on the instance and its data are deleted.",),
    )
)
