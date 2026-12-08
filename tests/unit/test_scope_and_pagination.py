from collections.abc import Iterator

import pytest

from openstack_mcp.core.errors import ErrorCategory, ToolError
from openstack_mcp.core.pagination import bounded, make_page
from openstack_mcp.core.scope import resolve_scope
from tests.conftest import PROJECT_A, PROJECT_B, make_settings


def _settings():  # type: ignore[no-untyped-def]
    return make_settings(
        clouds=[
            {"name": "prod", "regions": ["R1", "R2"], "projects": [PROJECT_A, PROJECT_B]},
            {"name": "lab"},
        ]
    )


def test_defaults() -> None:
    scope = resolve_scope(_settings(), None, None, None)
    assert scope.key() == ("prod", "R1", PROJECT_A)


def test_explicit_allowed() -> None:
    scope = resolve_scope(_settings(), "prod", "R2", PROJECT_B.upper())
    assert scope.key() == ("prod", "R2", PROJECT_B)


@pytest.mark.parametrize(
    ("cloud", "region", "project"),
    [
        ("nope", None, None),
        ("prod", "R9", None),
        ("prod", None, "c" * 32),
        ("lab", "R1", None),  # lab does not allow choosing a region
        ("lab", None, PROJECT_A),  # lab does not allow choosing a project
        ("prod", None, "../" + PROJECT_A),
    ],
)
def test_scope_denied(cloud: str, region: str | None, project: str | None) -> None:
    with pytest.raises(ToolError) as info:
        resolve_scope(_settings(), cloud, region, project)
    assert info.value.category == ErrorCategory.SCOPE_DENIED


def _counting(n: int, seen: list[int]) -> Iterator[int]:
    for i in range(n):
        seen.append(i)
        yield i


def test_bounded_consumes_at_most_limit_plus_one() -> None:
    seen: list[int] = []
    items, complete = bounded(_counting(10_000, seen), 5)
    assert items == [0, 1, 2, 3, 4]
    assert complete is False
    assert len(seen) == 6


def test_bounded_complete() -> None:
    items, complete = bounded(iter([1, 2]), 5)
    assert items == [1, 2]
    assert complete is True


class _Obj:
    def __init__(self, id: str) -> None:
        self.id = id


def test_page_marker() -> None:
    page = make_page([_Obj(str(i)) for i in range(5)], 3, lambda o: o.id, marker_supported=True)
    assert page.items == ["0", "1", "2"]
    assert page.complete is False
    assert page.next_marker == "2"
    no_marker = make_page([_Obj("x")] * 5, 3, lambda o: o.id, marker_supported=False)
    assert no_marker.next_marker is None
