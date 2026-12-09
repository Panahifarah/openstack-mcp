"""Print a Markdown coverage report: registry against the pinned OpenAPI index.

    uv run python scripts/openapi/coverage.py

Per service it shows the spec's operations (reads and writes) next to the resource types and
operations this server registers. Only declared REST calls are matched path by path; SDK-backed
descriptors call openstacksdk methods and carry no path, so for them the report compares counts
and is no measure of which spec operations are reachable.
"""

from __future__ import annotations

import json
import re
from collections import Counter
from pathlib import Path

from openstack_mcp.app import all_tool_specs
from openstack_mcp.config.settings import load_settings
from openstack_mcp.security.policy import Risk
from openstack_mcp.services import rest
from openstack_mcp.services.base import REGISTRY
from openstack_mcp.services.catalog import BY_TYPE

INDEX = json.loads((Path(__file__).resolve().parent / "index.json").read_text())


def _norm(path: str) -> str:
    return re.sub(r"\{[^}]+\}", "{}", path).rstrip("/") or "/"


def main() -> None:
    # Register every adapter the way the server does, at the highest policy level.
    settings = {"OPENSTACK_MCP_READ_ONLY": "false", "OPENSTACK_MCP_MAX_RISK": "high"}
    all_tool_specs(load_settings(settings), Risk.HIGH)
    resources = Counter(d.service_type for d in REGISTRY.resources.values())
    operations = Counter(d.service_type for d in REGISTRY.operations.values())
    declared: dict[str, set[tuple[str, str]]] = {}
    for call in rest.DECLARED:
        declared.setdefault(call.service_type, set()).add((call.method, _norm(call.path)))
    services = sorted(set(INDEX["services"]) | set(resources) | set(operations))
    pin = INDEX["pin"]
    print(f"Spec source: {pin['codegenerator_change']} ({pin['built']})\n")
    print(
        "| Service | Spec version | Spec reads | Spec writes | Our resource types | Our operations "
        "| Declared REST calls matched |"
    )
    print("|---|---|---|---|---|---|---|")
    for st in services:
        spec = INDEX["services"].get(st, {})
        ops = [o for v in spec.values() for o in v["operations"]]
        reads = sum(o["method"] == "GET" for o in ops)
        version = (
            ", ".join(f"v{m} (≤{v['max_microversion']})" for m, v in spec.items()) or "no spec"
        )
        paths = {(o["method"], _norm(o["path"])) for o in ops}
        calls = declared.get(st, set())
        matched = (
            f"{len(calls & paths)}/{len(calls)}"
            if calls and spec
            else ("—" if not calls else "no spec")
        )
        project = BY_TYPE[st].project if st in BY_TYPE else "?"
        writes = len(ops) - reads if spec else "—"
        print(
            f"| {st} ({project}) | {version} | {reads if spec else '—'} | {writes} | "
            f"{resources[st]} | {operations[st]} | {matched} |"
        )


if __name__ == "__main__":
    main()
