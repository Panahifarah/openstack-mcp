"""CloudKitty (rating) adapter over declared REST calls: cost summary and rating modules.

The summary is always filtered to the call's project. Rating modules are admin only.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, ClassVar, Literal

from pydantic import AwareDatetime, Field

from openstack_mcp.services import rest
from openstack_mcp.services.base import REGISTRY, Args, ResourceDescriptor, SdkModel

if TYPE_CHECKING:
    from collections.abc import Iterator
    from types import SimpleNamespace

    from openstack_mcp.core.execution import ExecutionContext

SERVICE = "rating"
SUMMARY = rest.RestCall(SERVICE, "GET", "2", "/summary")
MODULES = rest.RestCall(SERVICE, "GET", "1", "/rating/modules", "modules", id_key="module_id")
MODULE = rest.RestCall(SERVICE, "GET", "1", "/rating/modules/{module_id}", id_key="module_id")
ROWS = 1000  # CloudKitty pages by offset; one request of up to this many rows


class SummaryRow(SdkModel):
    begin: str | None = None
    end: str | None = None
    qty: float | None = None
    rate: float | None = None
    type: str | None = None
    resource_id: str | None = None


class SummaryFilters(Args):
    begin: AwareDatetime | None = Field(
        default=None, description="Start of the period; CloudKitty defaults to the month start."
    )
    end: AwareDatetime | None = None
    groupby: list[Literal["type", "resource_id"]] | None = Field(default=None, max_length=2)


class RatingModule(SdkModel):
    sdk_names: ClassVar[dict[str, str]] = {"id": "module_id", "hot_config": "hot-config"}
    id: str
    description: str | None = None
    enabled: bool | None = None
    priority: int | None = None
    hot_config: bool | None = None


def _summary(ctx: ExecutionContext, q: dict[str, Any]) -> Iterator[SimpleNamespace]:
    from types import SimpleNamespace

    pairs: list[tuple[str, Any]] = [("limit", ROWS)]
    for key in ("begin", "end"):
        if q.get(key) is not None:
            pairs.append((key, q[key].isoformat()))
    pairs += [("groupby", g) for g in q.get("groupby") or ()]
    if ctx.project_id is not None:
        pairs.append(("filters", f"project_id:{ctx.project_id}"))
    data = rest.request(ctx, SUMMARY, query=pairs) or {}
    columns = data.get("columns") or []
    for row in data.get("results") or []:
        yield SimpleNamespace(**dict(zip(columns, row, strict=False)))


REGISTRY.resource(
    ResourceDescriptor(
        SERVICE,
        "summary",
        "Rated usage of the project for a period: quantity and cost, optionally per type or "
        "resource.",
        SummaryRow,
        list_fn=lambda ctx, q, p: _summary(ctx, q),
        filters=SummaryFilters,
        declared_list=SUMMARY,
    )
)
REGISTRY.resource(
    ResourceDescriptor(
        SERVICE,
        "module",
        "Rating modules (hashmap, pyscripts, noop) and whether they are enabled.",
        RatingModule,
        list_fn=lambda ctx, q, p: rest.items(ctx, MODULES),
        get_fn=lambda ctx, i, p: rest.one(ctx, MODULE, {"module_id": i}),
        typical_role="admin",
        declared_list=MODULES,
    )
)
