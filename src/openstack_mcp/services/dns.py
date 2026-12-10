"""Designate (DNS) adapter.

Designate lists only the token's project unless the ``all-projects`` header is sent, which this
server never sends. Any change to a live record can redirect traffic, so record updates and
deletions are high risk.
"""

from __future__ import annotations

import re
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
    ensure_owned,
    owned_target,
)

if TYPE_CHECKING:
    from openstack.dns.v2._proxy import Proxy as DesignateProxy

    from openstack_mcp.core.execution import ExecutionContext
    from openstack_mcp.tools.spec import Target

SERVICE = "dns"

# A fully qualified name with the trailing dot, e.g. "www.example.org."
FQDN = r"^(\*\.)?([A-Za-z0-9_]([A-Za-z0-9_-]{0,61}[A-Za-z0-9_])?\.)+$"
RecordType = Literal["A", "AAAA", "CNAME", "MX", "TXT", "SRV", "NS", "PTR", "CAA", "SSHFP", "SPF"]


def _designate(ctx: ExecutionContext) -> DesignateProxy:
    return ctx.conn.dns


class Zone(SdkModel):
    id: str
    name: str | None = None
    email: str | None = None
    type: str | None = None
    status: str | None = None
    action: str | None = None
    ttl: int | None = None
    serial: int | None = None
    description: str | None = None
    project_id: str | None = None
    created_at: str | None = None
    updated_at: str | None = None


class Recordset(SdkModel):
    id: str
    name: str | None = None
    type: str | None = None
    records: list[str] = Field(default_factory=list)
    ttl: int | None = None
    status: str | None = None
    action: str | None = None
    description: str | None = None
    zone_id: str | None = None
    zone_name: str | None = None
    project_id: str | None = None
    updated_at: str | None = None

    @classmethod
    def from_sdk(cls, obj: Any) -> Any:
        model = super().from_sdk(obj)
        model.zone_id = getattr(obj, "zone_id", None)
        return model


class ZoneFilters(Args):
    name: str | None = Field(default=None, max_length=255)
    status: Literal["ACTIVE", "PENDING", "ERROR"] | None = None
    type: Literal["PRIMARY", "SECONDARY"] | None = None


class RecordsetFilters(Args):
    name: str | None = Field(default=None, max_length=255)
    type: RecordType | None = None
    data: str | None = Field(default=None, max_length=255, description="Match record data.")
    status: Literal["ACTIVE", "PENDING", "ERROR"] | None = None


def _owned_zone(ctx: ExecutionContext, zone_id: str) -> Any:
    zone = _designate(ctx).get_zone(zone_id)
    ensure_owned(ctx, zone, "project_id", "zone")
    return zone


REGISTRY.resource(
    ResourceDescriptor(
        SERVICE,
        "zone",
        "DNS zones of the project.",
        Zone,
        list_fn=lambda ctx, q, p: _designate(ctx).zones(**q),
        get_fn=lambda ctx, i, p: _designate(ctx).get_zone(i),
        filters=ZoneFilters,
        marker_supported=True,
        owner_attr="project_id",
    )
)
REGISTRY.resource(
    ResourceDescriptor(
        SERVICE,
        "recordset",
        "Record sets of one zone.",
        Recordset,
        list_fn=lambda ctx, q, p: _designate(ctx).recordsets(_owned_zone(ctx, p or ""), **q),
        get_fn=lambda ctx, i, p: _designate(ctx).get_recordset(i, _owned_zone(ctx, p or "")),
        filters=RecordsetFilters,
        marker_supported=True,
        owner_attr="project_id",
        parent="zone_id",
    )
)


# --------------------------------------------------------------------------- zones


class CreateZoneArgs(Args):
    name: str = Field(max_length=255, pattern=FQDN, description='With trailing dot: "example.org."')
    email: str = Field(max_length=255, pattern=r"^[^@\s]+@[^@\s]+$", description="Zone admin.")
    ttl: int | None = Field(default=None, ge=1, le=2147483647)
    description: str | None = Field(default=None, max_length=160)


def _create_zone(ctx: ExecutionContext, p: CreateZoneArgs) -> ActionResult:
    zone = _designate(ctx).create_zone(type="PRIMARY", **p.model_dump(exclude_none=True))
    ctx.targets.append(zone.id)
    ctx.accepted()
    return ActionResult(
        operation="dns.zone.create",
        resource_type="dns.zone",
        resource_id=zone.id,
        resource_name=zone.name,
        state=zone.status,
        final=False,
    )


class ZoneRef(Args):
    zone_id: Uuid


def _zone_deps(ctx: ExecutionContext, p: ZoneRef) -> list[str]:
    zone = _designate(ctx).get_zone(p.zone_id)
    records = count_upto(_designate(ctx).recordsets(zone))
    return [f"{records} record set(s), including the SOA and NS sets", f"status: {zone.status}"]


def _delete_zone(ctx: ExecutionContext, p: ZoneRef) -> ActionResult:
    _designate(ctx).delete_zone(p.zone_id, ignore_missing=False)
    ctx.accepted()
    return ActionResult(
        operation="dns.zone.delete",
        resource_type="dns.zone",
        resource_id=p.zone_id,
        state="PENDING",
        final=False,
    )


_zone_target = owned_target("dns.zone", lambda c, i: _designate(c).get_zone(i), "zone_id")

REGISTRY.operation(
    OperationDescriptor(
        SERVICE,
        "zone",
        "create",
        "Create zone",
        "Creates a primary DNS zone. Designate refuses names another project owns.",
        Risk.MEDIUM,
        CreateZoneArgs,
        _create_zone,
        consequences=(
            "The zone is served by Designate's name servers; delegate it at the parent zone for "
            "it to resolve publicly.",
        ),
    )
)
REGISTRY.operation(
    OperationDescriptor(
        SERVICE,
        "zone",
        "delete",
        "Delete zone",
        "Deletes a zone with all its records.",
        Risk.HIGH,
        ZoneRef,
        _delete_zone,
        target=_zone_target,
        dependencies=_zone_deps,
        consequences=("Every name in the zone stops resolving.",),
    )
)


# --------------------------------------------------------------------------- record sets


class RecordData(Args):
    records: list[str] = Field(min_length=1, max_length=100)
    ttl: int | None = Field(default=None, ge=1, le=2147483647)
    description: str | None = Field(default=None, max_length=160)

    @field_validator("records")
    @classmethod
    def _records(cls, v: list[str]) -> list[str]:
        for r in v:
            if not r or len(r) > 1024 or re.search(r"[\x00-\x1f\x7f]", r):
                raise ValueError("records must be 1-1024 printable characters each")
        return v


class CreateRecordsetArgs(ZoneRef, RecordData):
    name: str = Field(max_length=255, pattern=FQDN, description='"www.example.org." in the zone.')
    type: RecordType


def _in_zone(name: str, zone: str) -> bool:
    """The zone apex or a name below it, compared label by label."""
    name, zone = name.lower(), zone.lower()
    return name == zone or name.endswith("." + zone)


def _record_target(ctx: ExecutionContext, p: Any) -> Target:
    from openstack_mcp.tools.spec import Target

    zone = _owned_zone(ctx, p.zone_id)
    rid = getattr(p, "recordset_id", None)
    if rid is None:
        if not _in_zone(p.name, str(zone.name)):
            raise ToolError(
                ErrorCategory.INVALID_ARGUMENT, f"{p.name} is not inside zone {zone.name}."
            )
        return Target(type="dns.zone", id=zone.id, name=zone.name)
    rs = _designate(ctx).get_recordset(rid, zone)
    return Target(type="dns.recordset", id=rs.id, name=f"{rs.name} {rs.type}")


def _existing(ctx: ExecutionContext, p: Any) -> list[str]:
    zone = _designate(ctx).get_zone(p.zone_id)
    rid = getattr(p, "recordset_id", None)
    if rid is None:
        same = list(_designate(ctx).recordsets(zone, name=p.name, type=p.type))
        return [f"already exists: {p.name} {p.type} -> {', '.join(r.records or [])}" for r in same]
    rs = _designate(ctx).get_recordset(rid, zone)
    deps = [f"current: {rs.name} {rs.type} -> {', '.join(rs.records or [])} (TTL {rs.ttl})"]
    if new := getattr(p, "records", None):
        deps.append(f"new: {', '.join(new)}")
    return deps


def _create_recordset(ctx: ExecutionContext, p: CreateRecordsetArgs) -> ActionResult:
    attrs = p.model_dump(exclude_none=True, exclude={"zone_id"})
    rs = _designate(ctx).create_recordset(p.zone_id, **attrs)
    ctx.targets.append(rs.id)
    ctx.accepted()
    return ActionResult(
        operation="dns.recordset.create",
        resource_type="dns.recordset",
        resource_id=rs.id,
        resource_name=rs.name,
        state=rs.status,
        final=False,
        detail={"type": rs.type, "records": rs.records},
    )


class RecordsetRef(ZoneRef):
    recordset_id: Uuid


class UpdateRecordsetArgs(RecordsetRef, RecordData):
    pass


def _update_recordset(ctx: ExecutionContext, p: UpdateRecordsetArgs) -> ActionResult:
    current = _designate(ctx).get_recordset(p.recordset_id, p.zone_id)
    attrs = p.model_dump(exclude_none=True, exclude={"zone_id", "recordset_id"})
    rs = _designate(ctx).update_recordset(current, **attrs)
    ctx.accepted()
    return ActionResult(
        operation="dns.recordset.update",
        resource_type="dns.recordset",
        resource_id=rs.id,
        resource_name=rs.name,
        state=rs.status,
        final=False,
        detail={"records": rs.records},
    )


def _delete_recordset(ctx: ExecutionContext, p: RecordsetRef) -> ActionResult:
    _designate(ctx).delete_recordset(p.recordset_id, p.zone_id, ignore_missing=False)
    ctx.accepted()
    return ActionResult(
        operation="dns.recordset.delete",
        resource_type="dns.recordset",
        resource_id=p.recordset_id,
        state="PENDING",
        final=False,
    )


REGISTRY.operation(
    OperationDescriptor(
        SERVICE,
        "recordset",
        "create",
        "Create record set",
        "Adds a record set (name and type with one or more records) to a zone.",
        Risk.MEDIUM,
        CreateRecordsetArgs,
        _create_recordset,
        target=_record_target,
        dependencies=_existing,
        consequences=("The name starts resolving to these records once the zone is ACTIVE.",),
    )
)
REGISTRY.operation(
    OperationDescriptor(
        SERVICE,
        "recordset",
        "update",
        "Update record set",
        "Replaces the records, TTL or description of a record set.",
        Risk.HIGH,
        UpdateRecordsetArgs,
        _update_recordset,
        target=_record_target,
        dependencies=_existing,
        consequences=(
            "Clients follow the new records as cached answers expire (up to the old TTL).",
        ),
    )
)
REGISTRY.operation(
    OperationDescriptor(
        SERVICE,
        "recordset",
        "delete",
        "Delete record set",
        "Deletes a record set.",
        Risk.HIGH,
        RecordsetRef,
        _delete_recordset,
        target=_record_target,
        dependencies=_existing,
        consequences=("The name stops resolving for this type as caches expire.",),
    )
)
