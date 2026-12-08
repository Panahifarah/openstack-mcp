"""MCP-independent tool definitions: specs, previews and the result envelope."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from functools import cache
from typing import TYPE_CHECKING, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, create_model

from openstack_mcp.core.errors import ErrorCategory, ToolError
from openstack_mcp.core.scope import ScopeView
from openstack_mcp.security.policy import Risk

if TYPE_CHECKING:
    from openstack_mcp.core.execution import ExecutionContext

Status = Literal["ok", "completed", "accepted", "preview"]


class Target(BaseModel):
    model_config = ConfigDict(frozen=True)

    type: str
    id: str
    name: str | None = None


class Preview(BaseModel):
    """What an operation would do. Produced without changing anything."""

    action: str
    risk: str
    targets: list[Target] = Field(default_factory=list)
    consequences: list[str] = Field(default_factory=list)
    dependencies: list[str] = Field(
        default_factory=list,
        description="Related resources found during the preview that may block or be affected.",
    )
    notes: list[str] = Field(default_factory=list)


class Confirmation(BaseModel):
    token: str = Field(description="Pass as `confirmation_token` in an identical call to execute.")
    expires_in_seconds: int
    instructions: str


class ConfirmArgs(BaseModel):
    """Arguments every HIGH-risk tool accepts."""

    model_config = ConfigDict(extra="forbid")

    dry_run: bool = Field(
        default=False,
        description="Only return a preview. Nothing is changed and no token is issued.",
    )
    confirmation_token: str | None = Field(
        default=None,
        max_length=512,
        description="Token from a preview of this exact call. Without it, the call only previews.",
    )


class DryRunArgs(BaseModel):
    """Arguments every LOW or MEDIUM risk tool accepts."""

    model_config = ConfigDict(extra="forbid")

    dry_run: bool = Field(default=False, description="Only return a preview; nothing is changed.")


@cache
def envelope_model(data_model: type[BaseModel]) -> type[BaseModel]:
    """``{status, scope, data, preview, confirmation, warnings}`` around a tool's data model."""
    return create_model(
        f"{data_model.__name__}Result",
        __config__=ConfigDict(extra="forbid"),
        status=(
            Status,
            Field(
                description="ok/completed: done; accepted: request accepted, "
                "final state not confirmed; preview: nothing was changed."
            ),
        ),
        scope=(ScopeView | None, None),
        data=(data_model | None, None),  # type: ignore[arg-type]  # dynamic model type
        preview=(Preview | None, None),
        confirmation=(Confirmation | None, None),
        warnings=(list[str], Field(default_factory=list)),
    )


Handler = Callable[["ExecutionContext", Any], BaseModel]
PreviewFn = Callable[["ExecutionContext", Any], Preview]


@dataclass(frozen=True)
class ToolSpec:
    name: str
    title: str
    description: str
    input_model: type[BaseModel]
    output_model: type[BaseModel]
    risk: Risk
    toolset: str
    handler: Handler
    uses_cloud: bool = True
    service_type: str | None = None
    typical_role: str = "reader"
    idempotent: bool = False
    preview: PreviewFn | None = None
    # Per-call risk for tools that dispatch to several operations. ``risk`` is then the
    # highest risk the tool can reach, and is what decides whether it is listed at all.
    risk_for: Callable[[Any], Risk] | None = None

    def call_risk(self, args: BaseModel) -> Risk:
        if self.risk_for is None:
            return self.risk
        risk = self.risk_for(args)
        if risk > self.risk:
            # Never silently lower a risk: a dispatcher reaching past its ceiling is a bug.
            raise ToolError(ErrorCategory.POLICY_DENIED, "This operation is not allowed here.")
        return risk

    def __post_init__(self) -> None:
        if self.input_model.model_config.get("extra") != "forbid":
            raise ValueError(f"{self.name}: input model must forbid extra fields")
        if self.risk == Risk.HIGH:
            if self.preview is None:
                raise ValueError(f"{self.name}: HIGH risk tools need a preview function")
            if "confirmation_token" not in self.input_model.model_fields:
                raise ValueError(f"{self.name}: HIGH risk tools must accept confirmation_token")
        elif self.risk > Risk.READ and "dry_run" not in self.input_model.model_fields:
            raise ValueError(f"{self.name}: write tools must accept dry_run")

    @property
    def result_model(self) -> type[BaseModel]:
        return envelope_model(self.output_model)

    def full_description(self) -> str:
        lines = [self.description.strip(), ""]
        if self.risk_for is not None:
            lines.append(f"Risk: per call, as listed above; at most {self.risk.label}.")
        else:
            lines.append(f"Risk: {self.risk.label}.")
        if self.service_type:
            lines.append(f"Service: {self.service_type}; typical role: {self.typical_role}.")
        if self.risk == Risk.HIGH:
            lines.append(
                ("High-risk calls take two steps: " if self.risk_for else "Two steps: ")
                + "the first call returns a preview and a confirmation token; repeat "
                "the identical call with confirmation_token to execute. Show the preview to the "
                "user and get their explicit approval before confirming."
            )
        if self.risk > Risk.READ and (self.risk != Risk.HIGH or self.risk_for is not None):
            lines.append("Set dry_run=true to preview without changing anything.")
        return "\n".join(lines)
