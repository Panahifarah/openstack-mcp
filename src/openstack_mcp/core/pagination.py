"""Bounded listing and the list result envelope."""

from __future__ import annotations

from collections.abc import Callable, Iterable
from itertools import islice
from typing import Any, TypeVar

from pydantic import BaseModel, Field

T = TypeVar("T")


class Page[ItemT](BaseModel):
    """One page of a listing.

    ``complete`` is true when no more items exist. When false, pass ``next_marker`` as
    ``marker`` to get the next page (only if ``marker_supported``), or narrow the filters.
    """

    items: list[ItemT]
    count: int = Field(description="Number of items in this page.")
    limit: int
    complete: bool = Field(description="True when there are no more items to list.")
    next_marker: str | None = Field(
        default=None, description="Pass as `marker` to fetch the next page."
    )
    marker_supported: bool = Field(
        description="Whether this listing supports markers. When false and `complete` is false, "
        "narrow the filters instead."
    )


def bounded[T](source: Iterable[T], limit: int) -> tuple[list[T], bool]:
    """Consume at most ``limit + 1`` items. Returns ``(items[:limit], complete)``.

    The extra item only tells whether more exist; generators are never fully materialized.
    """
    taken = list(islice(source, limit + 1))
    return taken[:limit], len(taken) <= limit


def make_page[T, ItemT](
    source: Iterable[T],
    limit: int,
    convert: Callable[[T], ItemT],
    *,
    marker_supported: bool,
    marker_of: Callable[[T], Any] = lambda item: getattr(item, "id", None),
) -> Page[ItemT]:
    raw, complete = bounded(source, limit)
    items = [convert(r) for r in raw]
    next_marker = None
    if not complete and marker_supported and raw:
        marker = marker_of(raw[-1])
        next_marker = str(marker) if marker is not None else None
    return Page[ItemT](
        items=items,
        count=len(items),
        limit=limit,
        complete=complete,
        next_marker=next_marker,
        marker_supported=marker_supported,
    )
