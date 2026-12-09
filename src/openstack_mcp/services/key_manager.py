"""Barbican (key manager) adapter: secret, container and order metadata only.

Secret payloads are never fetched or returned. openstacksdk's ``get_secret`` downloads the payload
by default, so every read passes ``get_payload=False``. There is no secret creation: its payload
would pass through the model's context and the audit trail. Barbican lists only the token's
project's secrets (and those shared with the user through ACLs).
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Literal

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
    done,
)

if TYPE_CHECKING:
    from openstack.key_manager.v1._proxy import Proxy as BarbicanProxy

    from openstack_mcp.core.execution import ExecutionContext
    from openstack_mcp.tools.spec import Target

SERVICE = "key-manager"


def _barbican(ctx: ExecutionContext) -> BarbicanProxy:
    return ctx.conn.key_manager


def _ref_id(ref: Any) -> str | None:
    """The UUID at the end of a Barbican href; the href itself names an endpoint."""
    return str(ref).rstrip("/").rsplit("/", 1)[-1] if ref else None


class Secret(SdkModel):
    id: str
    name: str | None = None
    status: str | None = None
    secret_type: str | None = None
    algorithm: str | None = None
    bit_length: int | None = None
    mode: str | None = None
    content_types: dict[str, str] | None = None
    expires_at: str | None = None
    created_at: str | None = None
    updated_at: str | None = None
    consumer_count: int | None = None

    @classmethod
    def from_sdk(cls, obj: Any) -> Any:
        model = super().from_sdk(obj)
        consumers = getattr(obj, "consumers", None)
        model.consumer_count = len(consumers) if isinstance(consumers, list) else None
        return model


class SecretContainer(SdkModel):
    id: str
    name: str | None = None
    type: str | None = None
    status: str | None = None
    secret_ids: dict[str, str] = Field(default_factory=dict, description="Name to secret ID.")
    created_at: str | None = None

    @classmethod
    def from_sdk(cls, obj: Any) -> Any:
        model = super().from_sdk(obj)
        refs = getattr(obj, "secret_refs", None) or []
        model.secret_ids = {
            str(r.get("name") or i): _ref_id(r.get("secret_ref")) or ""
            for i, r in enumerate(refs)
            if isinstance(r, dict)
        }
        return model


class Order(SdkModel):
    id: str
    type: str | None = None
    status: str | None = None
    sub_status: str | None = None
    sub_status_message: str | None = None
    secret_id: str | None = None
    created_at: str | None = None

    @classmethod
    def from_sdk(cls, obj: Any) -> Any:
        model = super().from_sdk(obj)
        model.secret_id = _ref_id(getattr(obj, "secret_ref", None))
        return model


class SecretFilters(Args):
    name: str | None = Field(default=None, max_length=255)
    secret_type: (
        Literal["symmetric", "public", "private", "passphrase", "certificate", "opaque"] | None
    ) = None
    algorithm: str | None = Field(default=None, max_length=255)


REGISTRY.resource(
    ResourceDescriptor(
        SERVICE,
        "secret",
        "Secrets of the project: metadata only, never the payload.",
        Secret,
        list_fn=lambda ctx, q, p: _barbican(ctx).secrets(**q),
        get_fn=lambda ctx, i, p: _barbican(ctx).get_secret(i, get_payload=False),
        filters=SecretFilters,
        marker_supported=True,
    )
)
REGISTRY.resource(
    ResourceDescriptor(
        SERVICE,
        "container",
        "Secret containers (for example certificate bundles) of the project.",
        SecretContainer,
        list_fn=lambda ctx, q, p: _barbican(ctx).containers(**q),
        get_fn=lambda ctx, i, p: _barbican(ctx).get_container(i),
        marker_supported=True,
    )
)
REGISTRY.resource(
    ResourceDescriptor(
        SERVICE,
        "order",
        "Orders (requests for Barbican to generate secrets) of the project.",
        Order,
        list_fn=lambda ctx, q, p: _barbican(ctx).orders(**q),
        get_fn=lambda ctx, i, p: _barbican(ctx).get_order(i),
        marker_supported=True,
    )
)


class SecretRef(Args):
    secret_id: Uuid


class ContainerRef(Args):
    container_id: Uuid


def _secret_target(ctx: ExecutionContext, p: SecretRef) -> Target:
    from openstack_mcp.tools.spec import Target

    secret = _barbican(ctx).get_secret(p.secret_id, get_payload=False)
    return Target(type="key-manager.secret", id=p.secret_id, name=secret.name or None)


def _container_target(ctx: ExecutionContext, p: ContainerRef) -> Target:
    from openstack_mcp.tools.spec import Target

    container = _barbican(ctx).get_container(p.container_id)
    return Target(type="key-manager.container", id=p.container_id, name=container.name or None)


def _secret_deps(ctx: ExecutionContext, p: SecretRef) -> list[str]:
    from openstack import exceptions

    try:
        consumers = count_upto(_barbican(ctx).secret_consumers(p.secret_id))
    except exceptions.NotSupported:
        # The consumer API needs microversion 1.1 (Barbican 2023.1 and later).
        return ["WARNING: this Barbican cannot list consumers; services may still use the secret"]
    deps = [f"{consumers} registered consumer(s)"]
    if consumers != "0":
        deps.append(
            "WARNING: registered consumers (for example Octavia listeners or encrypted volumes) "
            "stop working, and encrypted data may become unreadable"
        )
    return deps


def _delete_secret(ctx: ExecutionContext, p: SecretRef) -> ActionResult:
    _barbican(ctx).delete_secret(p.secret_id, ignore_missing=False)
    return done("key-manager.secret.delete", "key-manager.secret", rid=p.secret_id)


def _delete_container(ctx: ExecutionContext, p: ContainerRef) -> ActionResult:
    _barbican(ctx).delete_container(p.container_id, ignore_missing=False)
    return done("key-manager.container.delete", "key-manager.container", rid=p.container_id)


REGISTRY.operation(
    OperationDescriptor(
        SERVICE,
        "secret",
        "delete",
        "Delete secret",
        "Deletes a secret and its payload.",
        Risk.HIGH,
        SecretRef,
        _delete_secret,
        target=_secret_target,
        dependencies=_secret_deps,
        consequences=(
            "The payload is deleted permanently; anything encrypted with it cannot be decrypted "
            "again.",
        ),
    )
)
REGISTRY.operation(
    OperationDescriptor(
        SERVICE,
        "container",
        "delete",
        "Delete secret container",
        "Deletes a container. The secrets it references are kept.",
        Risk.HIGH,
        ContainerRef,
        _delete_container,
        target=_container_target,
        consequences=("Services that reference the container (for example TLS listeners) break.",),
    )
)
