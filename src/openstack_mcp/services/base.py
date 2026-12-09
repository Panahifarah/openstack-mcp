"""Service adapter building blocks: resource and operation descriptors.

Adapters declare what exists; they never decide policy. The executor authorizes, the
descriptors fetch, convert and act. Output models are field allowlists: anything not listed
(passwords, private keys, user data, connection info) can never reach a client.
"""

from __future__ import annotations

import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Annotated, Any, ClassVar

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from openstack_mcp.core.errors import ErrorCategory, ToolError
from openstack_mcp.security.policy import Risk
from openstack_mcp.services.registry import IMPLEMENTATION
from openstack_mcp.tools.spec import Preview, Target

if TYPE_CHECKING:
    from openstack_mcp.core.execution import ExecutionContext
    from openstack_mcp.services.rest import RestCall

# IDs and names are passed to the SDK, which builds URLs from them. Path separators, query
# characters and whitespace are never valid in OpenStack IDs, so they are rejected outright.
ResourceId = Annotated[
    str,
    Field(min_length=1, max_length=255, pattern=r"^[A-Za-z0-9][A-Za-z0-9_.:@-]*$"),
]
UUID_PATTERN = r"^[0-9a-fA-F]{8}-?([0-9a-fA-F]{4}-?){3}[0-9a-fA-F]{12}$"
Uuid = Annotated[str, Field(pattern=UUID_PATTERN, description="UUID of the resource.")]
NameOrId = Annotated[
    str,
    Field(
        min_length=1,
        max_length=255,
        # Spaces may appear inside names; control characters (CR, LF, NUL, ...) never do.
        pattern=r"^[^/?#\s][^/?#\x00-\x1f\x7f]*$",
        description="Name or ID. An ambiguous name is an error, never a guess.",
    ),
]


class Args(BaseModel):
    model_config = ConfigDict(extra="forbid")


class SdkModel(BaseModel):
    """Output model built from an SDK resource by field allowlist."""

    model_config = ConfigDict(extra="ignore")
    sdk_names: ClassVar[dict[str, str]] = {}

    @classmethod
    def from_sdk(cls, obj: Any) -> Any:
        if hasattr(obj, "to_dict"):
            raw = obj.to_dict(computed=False)
        elif isinstance(obj, dict):
            raw = obj
        else:
            raw = vars(obj)
        data = {}
        for name in cls.model_fields:
            key = cls.sdk_names.get(name, name)
            if key in raw:
                data[name] = raw[key]
        return cls.model_validate(data)


# --------------------------------------------------------------------------- resources

ListFn = Callable[["ExecutionContext", dict[str, Any], str | None], Iterable[Any]]
GetFn = Callable[["ExecutionContext", str, str | None], Any]


@dataclass(frozen=True)
class ResourceDescriptor:
    service_type: str
    name: str  # short name, e.g. "server"
    description: str
    model: type[SdkModel]
    list_fn: ListFn
    get_fn: GetFn | None = None
    filters: type[BaseModel] = Args
    marker_supported: bool = False
    owner_attr: str | None = None  # attribute holding the owning project ID
    parent: str | None = None  # name of the required parent ID, e.g. "server_id"
    typical_role: str = "reader"
    toolset: str = "generic"
    # Adapter-only services: the declared REST call behind list_fn, so tests can check the
    # filters against the service's OpenAPI spec.
    declared_list: RestCall | None = None

    @property
    def key(self) -> str:
        return f"{self.service_type}.{self.name}"


@dataclass(frozen=True)
class OperationDescriptor:
    service_type: str
    resource: str
    action: str
    title: str
    description: str
    risk: Risk
    params: type[BaseModel]
    run: Callable[[ExecutionContext, Any], BaseModel]
    target: Callable[[ExecutionContext, Any], Target] | None = None
    consequences: tuple[str, ...] = ()
    dependencies: Callable[[ExecutionContext, Any], list[str]] | None = None
    typical_role: str = "member"
    idempotent: bool = False
    declared_rest: bool = False

    @property
    def key(self) -> str:
        return f"{self.service_type}.{self.resource}.{self.action}"

    def preview(self, ctx: ExecutionContext, params: Any) -> Preview:
        targets = [self.target(ctx, params)] if self.target else []
        deps = self.dependencies(ctx, params) if self.dependencies else []
        notes = []
        if self.target is None:
            notes.append("Arguments were validated; the request was not sent to OpenStack.")
        notes.append("A preview does not guarantee that the operation will succeed.")
        return Preview(
            action=self.title,
            risk=self.risk.label,
            targets=targets,
            consequences=list(self.consequences) or [self.description],
            dependencies=deps,
            notes=notes,
        )

    def execute(self, ctx: ExecutionContext, params: Any) -> BaseModel:
        if self.target is not None:
            target = self.target(ctx, params)
            ctx.targets.append(target.id)
        return self.run(ctx, params)


@dataclass
class ServiceRegistry:
    resources: dict[str, ResourceDescriptor] = field(default_factory=dict)
    operations: dict[str, OperationDescriptor] = field(default_factory=dict)

    def resource(self, descriptor: ResourceDescriptor) -> ResourceDescriptor:
        if descriptor.key in self.resources:
            raise ValueError(f"duplicate resource {descriptor.key}")
        self.resources[descriptor.key] = descriptor
        IMPLEMENTATION.add_read(descriptor.service_type, descriptor.name)
        return descriptor

    def operation(self, descriptor: OperationDescriptor) -> OperationDescriptor:
        if descriptor.key in self.operations:
            raise ValueError(f"duplicate operation {descriptor.key}")
        if descriptor.params.model_config.get("extra") != "forbid":
            raise ValueError(f"{descriptor.key}: params must forbid extra fields")
        if descriptor.risk == Risk.HIGH and descriptor.target is None:
            raise ValueError(f"{descriptor.key}: HIGH risk operations need a target for preview")
        self.operations[descriptor.key] = descriptor
        IMPLEMENTATION.add_action(
            descriptor.service_type, descriptor.key, declared_rest=descriptor.declared_rest
        )
        return descriptor


REGISTRY = ServiceRegistry()


# --------------------------------------------------------------------------- helpers


def validate_params(model: type[BaseModel], raw: dict[str, Any], label: str) -> Any:
    try:
        return model.model_validate(raw)
    except ValidationError as exc:
        problems = [
            {"field": ".".join(str(p) for p in e["loc"]) or label, "problem": e["msg"]}
            for e in exc.errors(include_input=False, include_url=False)
        ]
        raise ToolError(
            ErrorCategory.INVALID_ARGUMENT,
            f"The {label} do not match the expected schema.",
            details={"problems": problems[:20]},
        ) from None


def ensure_owned(ctx: ExecutionContext, obj: Any, owner_attr: str | None, kind: str) -> None:
    """Refuse resources that belong to a project other than the call's project.

    An identity with an admin role can often read or change other projects' resources by ID;
    this keeps every call inside its reported scope.
    """
    if owner_attr is None or ctx.project_id is None:
        return
    owner = getattr(obj, owner_attr, None)
    if owner is not None and owner != ctx.project_id:
        raise ToolError(
            ErrorCategory.SCOPE_DENIED,
            f"The {kind} belongs to a different project than this call's scope. Select that "
            "project explicitly (if allowed) instead.",
        )


def wait_seconds(ctx: ExecutionContext) -> float:
    limits = ctx.settings.limits
    return max(5.0, min(limits.wait_timeout_seconds, limits.call_timeout_seconds - 5.0))


def poll(
    fetch: Callable[[], Any],
    done: Callable[[Any], bool],
    failed: Callable[[Any], bool],
    timeout: float,
    interval: float = 2.0,
) -> tuple[Any, bool]:
    """Poll until ``done`` or ``failed`` or timeout. Returns (last value, reached_done)."""
    deadline = time.monotonic() + timeout
    value = fetch()
    while not done(value):
        if failed(value):
            return value, False
        if time.monotonic() >= deadline:
            return value, False
        time.sleep(interval)
        value = fetch()
    return value, True


class ActionResult(BaseModel):
    """Result of an action on one resource."""

    operation: str
    resource_type: str
    resource_id: str | None = None
    resource_name: str | None = None
    state: str | None = Field(default=None, description="Last observed status of the resource.")
    final: bool = Field(
        description="True when the final state was observed. False means the request was "
        "accepted and the resource may still be changing."
    )
    detail: dict[str, Any] = Field(default_factory=dict)


def owned_target(
    kind: str,
    getter: Callable[[ExecutionContext, str], Any],
    id_field: str,
    owner_attr: str | None = "project_id",
) -> Callable[[ExecutionContext, Any], Target]:
    """Target function for an operation on one resource: look it up and check ownership."""

    def target(ctx: ExecutionContext, params: Any) -> Target:
        obj = getter(ctx, getattr(params, id_field))
        ensure_owned(ctx, obj, owner_attr, kind)
        return Target(type=kind, id=str(obj.id), name=getattr(obj, "name", None) or None)

    return target


def done(
    op: str, rtype: str, obj: Any = None, *, rid: str | None = None, **detail: Any
) -> ActionResult:
    """Result of a synchronous operation whose effect is immediate."""
    return ActionResult(
        operation=op,
        resource_type=rtype,
        resource_id=str(getattr(obj, "id", None) or rid) if (obj is not None or rid) else None,
        resource_name=getattr(obj, "name", None) if obj is not None else None,
        state=getattr(obj, "status", None) if obj is not None else None,
        final=True,
        detail=detail,
    )


def own_project(ctx: ExecutionContext, query: dict[str, Any]) -> dict[str, Any]:
    """Pin a listing to the call's project.

    Some services (Neutron) return every project's resources to an admin credential; the
    explicit filter keeps listings inside the reported scope.
    """
    if ctx.project_id is not None:
        query = {**query, "project_id": ctx.project_id}
    return query


def count_upto(items: Iterable[Any], cap: int = 50) -> str:
    """Count at most ``cap`` items of a (paginated) iterable: "3", or "50+" when capped."""
    n = 0
    for _ in items:
        n += 1
        if n > cap:
            return f"{cap}+"
    return str(n)


def poll_gone(fetch: Callable[[], Any], timeout: float, interval: float = 2.0) -> bool:
    """Poll until ``fetch`` raises NotFound. Returns whether the resource disappeared."""
    from openstack import exceptions

    deadline = time.monotonic() + timeout
    while True:
        try:
            fetch()
        except exceptions.NotFoundException:
            return True
        if time.monotonic() >= deadline:
            return False
        time.sleep(interval)
