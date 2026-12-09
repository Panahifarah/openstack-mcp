"""Trove (database) adapter: instances, their databases and users, flavors.

User passwords are never returned and users cannot be created here: a password would pass through
the model's context. Trove lists only the token's project.
"""

from __future__ import annotations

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
    owned_target,
)

if TYPE_CHECKING:
    from openstack.database.v1._proxy import Proxy as TroveProxy

    from openstack_mcp.core.execution import ExecutionContext

SERVICE = "database"


def _trove(ctx: ExecutionContext) -> TroveProxy:
    return ctx.conn.database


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
        list_fn=lambda ctx, q, p: _trove(ctx).instances(**q),
        get_fn=lambda ctx, i, p: _trove(ctx).get_instance(i),
        marker_supported=True,
    )
)
REGISTRY.resource(
    ResourceDescriptor(
        SERVICE,
        "database",
        "Databases (schemas) of one instance.",
        Database,
        list_fn=lambda ctx, q, p: _trove(ctx).databases(p or "", **q),
        parent="instance_id",
    )
)
REGISTRY.resource(
    ResourceDescriptor(
        SERVICE,
        "user",
        "Database users of one instance. Passwords are never returned.",
        DbUser,
        list_fn=lambda ctx, q, p: _trove(ctx).users(p or "", **q),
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
    inst = _trove(ctx).get_instance(p.instance_id)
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
        target=owned_target(
            "database.instance", lambda c, i: _trove(c).get_instance(i), "instance_id", None
        ),
        dependencies=_deps,
        consequences=("Every database on the instance and its data are deleted.",),
    )
)
