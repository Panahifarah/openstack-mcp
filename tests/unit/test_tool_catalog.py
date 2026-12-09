"""Invariants of the whole tool catalog, at every policy level."""

from __future__ import annotations

from typing import Any

import pytest
from pydantic import BaseModel, ConfigDict

from openstack_mcp.app import build_application
from openstack_mcp.core.errors import ToolError
from openstack_mcp.mcp.server import compact
from openstack_mcp.security.policy import Risk
from openstack_mcp.services.base import REGISTRY
from openstack_mcp.tools.spec import ToolSpec
from tests.conftest import make_settings

LEVELS = ["read", "low", "medium", "high"]


def catalog(level: str) -> Any:
    policy = {"read_only": level == "read", "max_risk": level}
    settings = make_settings(clouds=[{"name": "test", "policy": policy}])
    return build_application(settings, connection_factory=lambda p, r: None).catalog


@pytest.mark.parametrize("level", LEVELS)
def test_catalog_respects_policy(level: str) -> None:
    cat = catalog(level)
    ceiling = Risk.parse(level)
    for spec in cat.specs.values():
        assert spec.risk <= ceiling, spec.name
        props = spec.input_model.model_fields
        if spec.risk == Risk.HIGH:
            assert "confirmation_token" in props, spec.name
        if spec.risk > Risk.READ:
            assert "dry_run" in props, spec.name
    for tool in cat.tools:
        assert tool.input_schema["additionalProperties"] is False, tool.name
        assert tool.annotations is not None
        assert tool.annotations.read_only_hint == (cat.specs[tool.name].risk == Risk.READ)


def test_dispatch_enum_matches_policy() -> None:
    def actions(level: str) -> set[str]:
        tool = next(t for t in catalog(level).tools if t.name == "server_action")
        return set(tool.input_schema["properties"]["action"]["enum"])

    assert "stop" not in actions("low")
    assert "start" in actions("low")
    assert "stop" in actions("high")


def test_descriptor_registry_invariants() -> None:
    for key, op in REGISTRY.operations.items():
        assert key == f"{op.service_type}.{op.resource}.{op.action}"
        assert op.params.model_config.get("extra") == "forbid", key
        if op.risk == Risk.HIGH:
            assert op.target is not None, key
        for name in op.params.model_fields:
            assert "password" not in name, key
            # An ID that names a secret (secret_id) is fine; a value that is one is not.
            assert "secret" not in name or name.endswith("_id"), key
    for desc in REGISTRY.resources.values():
        for name in desc.model.model_fields:
            assert name not in {"password", "admin_password", "private_key", "secret"}, desc.key
            assert name != "user_data", desc.key


def test_compact_keeps_properties_named_title() -> None:
    schema = {
        "title": "X",
        "properties": {"title": {"title": "Title", "type": "string"}},
        "$defs": {"title": {"title": "T", "type": "object"}},
    }
    assert compact(schema) == {
        "properties": {"title": {"type": "string"}},
        "$defs": {"title": {"type": "object"}},
    }


def test_list_operations_schema_keeps_title_property() -> None:
    tool = next(t for t in catalog("read").tools if t.name == "list_operations")
    defs = tool.output_schema["$defs"]
    assert "title" in defs["OperationInfo"]["properties"]


class _Args(BaseModel):
    model_config = ConfigDict(extra="forbid")
    dry_run: bool = False


def test_call_risk_never_exceeds_ceiling() -> None:
    spec = ToolSpec(
        name="x",
        title="x",
        description="x",
        input_model=_Args,
        output_model=_Args,
        risk=Risk.LOW,
        toolset="generic",
        handler=lambda ctx, a: a,
        risk_for=lambda a: Risk.HIGH,
    )
    with pytest.raises(ToolError) as err:
        spec.call_risk(_Args())
    assert err.value.category.value == "policy_denied"
