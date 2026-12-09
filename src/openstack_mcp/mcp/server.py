"""MCP protocol layer: the low-level ``mcp`` Server driven by the ToolSpec registry.

Nothing here knows about OpenStack. It converts specs to MCP tool definitions, injects the
configured scope allowlists into the JSON Schemas, and maps execution outcomes to results.
"""

from __future__ import annotations

import copy
import hashlib
import json
import logging
from importlib import resources
from typing import Any

import mcp.types as types
from mcp.server.context import ServerRequestContext
from mcp.server.lowlevel import Server
from mcp.shared.exceptions import NoBackChannelError

from openstack_mcp import __version__
from openstack_mcp.config.settings import Settings
from openstack_mcp.core.execution import (
    Approval,
    ApprovalRequest,
    Approver,
    Executor,
    InputRequired,
)
from openstack_mcp.tools.spec import ToolSpec

log = logging.getLogger(__name__)

SERVER_NAME = "openstack-mcp"


def load_instructions() -> str:
    return resources.files("openstack_mcp").joinpath("server_instructions.md").read_text("utf-8")


def _set_enum(schema: dict[str, Any], prop: str, values: list[str]) -> None:
    """Restrict an optional string property to ``values`` (keeping ``null``)."""
    target = schema.get("properties", {}).get(prop)
    if target is None:
        return
    branches = target.get("anyOf")
    if branches:
        for branch in branches:
            if branch.get("type") == "string":
                branch["enum"] = values
    elif target.get("type") == "string":
        target["enum"] = values


def _drop(schema: dict[str, Any], prop: str) -> None:
    schema.get("properties", {}).pop(prop, None)
    if "required" in schema:
        schema["required"] = [r for r in schema["required"] if r != prop]


def compact(schema: Any) -> Any:
    """Drop the ``title`` annotations pydantic adds to every schema node.

    They repeat the property names and make up a large part of each tool definition. A
    *property* called ``title`` is kept: only string-valued annotation keys are removed.
    """
    if isinstance(schema, list):
        return [compact(v) for v in schema]
    if not isinstance(schema, dict):
        return schema
    out: dict[str, Any] = {}
    for key, value in schema.items():
        if key == "title" and isinstance(value, str):
            continue
        if key in ("properties", "$defs") and isinstance(value, dict):
            out[key] = {name: compact(sub) for name, sub in value.items()}
        else:
            out[key] = compact(value)
    return out


def input_schema(spec: ToolSpec, settings: Settings) -> dict[str, Any]:
    schema: dict[str, Any] = compact(copy.deepcopy(spec.input_model.model_json_schema()))
    schema.setdefault("additionalProperties", False)
    if not spec.uses_cloud:
        return schema
    clouds = [c.name for c in settings.clouds]
    regions = sorted({r for c in settings.clouds for r in c.regions})
    projects = sorted({p for c in settings.clouds for p in c.projects})
    if len(clouds) > 1:
        _set_enum(schema, "cloud", clouds)
    else:
        _drop(schema, "cloud")
    if regions:
        _set_enum(schema, "region", regions)
    else:
        _drop(schema, "region")
    if projects:
        _set_enum(schema, "project", projects)
    else:
        _drop(schema, "project")
    return schema


def to_mcp_tool(spec: ToolSpec, settings: Settings) -> types.Tool:
    from openstack_mcp.security.policy import Risk

    read_only = spec.risk == Risk.READ
    return types.Tool(
        name=spec.name,
        title=spec.title,
        description=spec.full_description(),
        input_schema=input_schema(spec, settings),
        output_schema=compact(spec.result_model.model_json_schema()),
        annotations=types.ToolAnnotations(
            title=spec.title,
            read_only_hint=read_only,
            destructive_hint=spec.risk == Risk.HIGH,
            idempotent_hint=spec.idempotent or read_only,
            open_world_hint=spec.uses_cloud,
        ),
        meta={
            "io.github.openstack-mcp/risk": spec.risk.label,
            "io.github.openstack-mcp/toolset": spec.toolset,
        },
    )


class ToolCatalog:
    """The tools this server instance exposes, filtered by policy and toolsets."""

    def __init__(self, specs: list[ToolSpec], settings: Settings, max_risk: int) -> None:
        enabled = settings.toolsets
        selected = [
            s
            for s in specs
            if s.risk <= max_risk
            and (enabled is None or s.toolset in enabled or s.toolset == "context")
        ]
        names = [s.name for s in selected]
        if len(set(names)) != len(names):
            raise ValueError("duplicate tool names")
        self.specs: dict[str, ToolSpec] = {
            s.name: s for s in sorted(selected, key=lambda s: s.name)
        }
        self._tools = [to_mcp_tool(s, settings) for s in self.specs.values()]

    @property
    def tools(self) -> list[types.Tool]:
        return list(self._tools)


# --------------------------------------------------------------------------- human approval

# The newest protocol drops server-to-client requests; questions ride on InputRequiredResult.
MRTR_SINCE = "2026-07-28"
APPROVAL_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "approve": {
            "type": "boolean",
            "title": "Approve",
            "description": "Run this operation now.",
            "default": False,
        }
    },
    "required": ["approve"],
}


def _can_elicit(ctx: ServerRequestContext[Any]) -> bool:
    caps = ctx.session.client_capabilities
    elicitation = caps.elicitation if caps else None
    if elicitation is None:
        return False
    # An empty capability object (protocol 2025-06-18) means form mode.
    return elicitation.form is not None or elicitation.url is None


def approval_message(req: ApprovalRequest) -> str:
    args = json.dumps(dict(req.arguments), sort_keys=True, default=str)
    if len(args) > 600:
        args = args[:600] + "…"
    project = req.scope.project_id or "(the profile default)"
    return (
        f'Approve the {req.risk.label}-risk operation "{req.title}" ({req.tool})?\n'
        f"Cloud: {req.scope.cloud}; region: {req.scope.region or '(default)'}; "
        f"project: {project}.\nArguments: {args}"
    )


def _decision(result: Any) -> Approval:
    if not isinstance(result, types.ElicitResult) or result.action != "accept":
        return Approval.DECLINED
    return Approval.APPROVED if (result.content or {}).get("approve") is True else Approval.DECLINED


def approver(ctx: ServerRequestContext[Any], params: types.CallToolRequestParams) -> Approver:
    """Ask the human through MCP elicitation, in whichever way the protocol era allows."""

    async def approve(req: ApprovalRequest) -> Approval:
        if not _can_elicit(ctx):
            return Approval.UNAVAILABLE
        message = approval_message(req)
        if ctx.protocol_version >= MRTR_SINCE:
            # Bound to this token: an answer given for another call does not match.
            key = "approve-" + hashlib.sha256(req.token.encode()).hexdigest()[:16]
            answer = (params.input_responses or {}).get(key)
            if answer is None:
                form = types.ElicitRequestFormParams(
                    message=message, requested_schema=APPROVAL_SCHEMA
                )
                raise InputRequired(
                    types.InputRequiredResult(
                        input_requests={key: types.ElicitRequest(params=form)}
                    )
                )
            return _decision(answer)
        try:
            result = await ctx.session.elicit_form(
                message, APPROVAL_SCHEMA, related_request_id=ctx.request_id
            )
        except NoBackChannelError:  # e.g. stateless HTTP: nowhere to send the question
            return Approval.UNAVAILABLE
        return _decision(result)

    return approve


def build_server(catalog: ToolCatalog, executor: Executor) -> Server[Any]:
    async def on_list_tools(
        ctx: ServerRequestContext[Any], params: types.PaginatedRequestParams | None
    ) -> types.ListToolsResult:
        return types.ListToolsResult(tools=catalog.tools)

    async def on_call_tool(
        ctx: ServerRequestContext[Any], params: types.CallToolRequestParams
    ) -> types.CallToolResult | types.InputRequiredResult:
        spec = catalog.specs.get(params.name)
        if spec is None:
            return types.CallToolResult(
                content=[types.TextContent(type="text", text=f"Unknown tool {params.name!r}.")],
                is_error=True,
            )
        try:
            outcome = await executor.call(spec, params.arguments, approver(ctx, params))
        except InputRequired as pending:
            result: types.InputRequiredResult = pending.result
            return result
        return types.CallToolResult(
            content=[types.TextContent(type="text", text=outcome.text)],
            structured_content=None if outcome.is_error else outcome.payload,
            is_error=outcome.is_error,
        )

    return Server(
        SERVER_NAME,
        version=__version__,
        title="OpenStack MCP server",
        instructions=load_instructions(),
        on_list_tools=on_list_tools,
        on_call_tool=on_call_tool,
    )
