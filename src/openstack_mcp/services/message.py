"""Zaqar (messaging) adapter: read-only queues and subscriptions.

Message bodies are never read. A subscriber is usually a webhook URL or an e-mail address and can
carry tokens, so only its scheme is returned, never the address or the subscription options.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any
from urllib.parse import urlsplit

from openstack_mcp.services.base import REGISTRY, ResourceDescriptor, SdkModel

if TYPE_CHECKING:
    from openstack.message.v2._proxy import Proxy as ZaqarProxy

    from openstack_mcp.core.execution import ExecutionContext

SERVICE = "message"


def _zaqar(ctx: ExecutionContext) -> ZaqarProxy:
    return ctx.conn.message


class Queue(SdkModel):
    name: str
    description: str | None = None
    default_message_ttl: int | None = None
    max_messages_post_size: int | None = None


class Subscription(SdkModel):
    """The subscriber address and options are not returned."""

    id: str
    subscriber_scheme: str | None = None
    ttl: int | None = None
    age: int | None = None
    source: str | None = None

    @classmethod
    def from_sdk(cls, obj: Any) -> Any:
        model = super().from_sdk(obj)
        subscriber = getattr(obj, "subscriber", None)
        model.subscriber_scheme = urlsplit(str(subscriber)).scheme or None if subscriber else None
        return model


REGISTRY.resource(
    ResourceDescriptor(
        SERVICE,
        "queue",
        "Message queues of the project (no messages).",
        Queue,
        list_fn=lambda ctx, q, p: _zaqar(ctx).queues(**q),
        get_fn=lambda ctx, i, p: _zaqar(ctx).get_queue(i),
        marker_supported=True,
    )
)
REGISTRY.resource(
    ResourceDescriptor(
        SERVICE,
        "subscription",
        "Subscriptions of one queue: scheme and TTL only.",
        Subscription,
        list_fn=lambda ctx, q, p: _zaqar(ctx).subscriptions(p or "", **q),
        parent="queue_name",
    )
)
