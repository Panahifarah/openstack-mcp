"""Generic lists drop rows of other projects, as single gets refuse them.

Several APIs list every project's resources to an admin credential unless asked not to. Any
resource that declares an owner attribute is filtered in tools/factory.py, whatever its adapter
sends; Aodh stands in here, answering as if it ignored the project filter.
"""

from __future__ import annotations

from typing import Any

import pytest

from tests.conftest import PROJECT_A, PROJECT_B, FakeCloud
from tests.unit.test_declared_services import AODH, alarm, app
from tests.unit.test_service_tools import call

pytestmark = pytest.mark.anyio


def rows(*owners: str | None) -> list[dict[str, Any]]:
    out = []
    for i, owner in enumerate(owners, start=1):
        row = alarm(alarm_id=f"a1a00000-0000-0000-0000-{i:012d}", name=f"alarm-{i}")
        if owner is None:
            row.pop("project_id", None)
        else:
            row["project_id"] = owner
        out.append(row)
    return out


async def test_rows_of_other_projects_are_dropped_with_a_warning(fake_cloud: FakeCloud) -> None:
    application = app(fake_cloud)
    fake_cloud.mocker.get(f"{AODH}/v2/alarms", json=rows(PROJECT_A, PROJECT_B, None))
    out = await call(application, "list_resources", {"resource": "alarm.alarm"})
    assert not out.is_error, out.payload
    names = [item["name"] for item in out.payload["data"]["items"]]
    assert names == ["alarm-1", "alarm-3"]  # no owner value: kept, as a get would
    assert PROJECT_B not in out.text
    assert any("other projects" in w for w in out.payload["warnings"])


async def test_own_rows_only_need_no_warning(fake_cloud: FakeCloud) -> None:
    application = app(fake_cloud)
    fake_cloud.mocker.get(f"{AODH}/v2/alarms", json=rows(PROJECT_A, PROJECT_A))
    out = await call(application, "list_resources", {"resource": "alarm.alarm"})
    assert out.payload["data"]["count"] == 2
    assert not out.payload.get("warnings")


async def test_dropped_rows_do_not_shorten_the_page(fake_cloud: FakeCloud) -> None:
    application = app(fake_cloud)
    fake_cloud.mocker.get(
        f"{AODH}/v2/alarms", json=rows(PROJECT_B, PROJECT_A, PROJECT_B, PROJECT_A, PROJECT_A)
    )
    out = await call(application, "list_resources", {"resource": "alarm.alarm", "limit": 2})
    data = out.payload["data"]
    assert [item["name"] for item in data["items"]] == ["alarm-2", "alarm-4"]
    assert data["complete"] is False
    assert data["next_marker"] == "a1a00000-0000-0000-0000-000000000004"
