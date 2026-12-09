"""The execution engine: the only path from a tool call to OpenStack.

Order for every call: validate input, resolve scope, authorize, confirmation (HIGH), run the
handler in a bounded worker thread with a deadline, normalize errors, audit, size cap.
"""

from __future__ import annotations

import json
import logging
import time
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any, cast

import anyio
import anyio.to_thread
from openstack.connection import Connection
from openstack.identity.v3._proxy import Proxy as IdentityV3
from openstack.image.v2._proxy import Proxy as ImageV2
from pydantic import BaseModel, ValidationError

from openstack_mcp.config.settings import Settings
from openstack_mcp.core.connection import ConnectionManager
from openstack_mcp.core.errors import ErrorCategory, ToolError, normalize_exception
from openstack_mcp.core.ratelimit import RateLimiter
from openstack_mcp.core.scope import ExecutionScope, ScopeView, resolve_scope
from openstack_mcp.security.audit import AuditLog
from openstack_mcp.security.confirmation import EXCLUDED_ARGS, ConfirmationManager
from openstack_mcp.security.policy import PolicyEngine, Risk
from openstack_mcp.tools.spec import Confirmation, Preview, PreviewFn, Status, ToolSpec

log = logging.getLogger(__name__)


class ExecutionContext:
    """What a handler sees. Created per call; handlers run in a worker thread."""

    def __init__(
        self,
        settings: Settings,
        scope: ExecutionScope | None,
        conn: Any = None,
        project_id: str | None = None,
    ) -> None:
        self.settings = settings
        self.scope = scope
        self._conn = conn
        self._project_id = project_id
        self.warnings: list[str] = []
        self.status: Status | None = None
        self.targets: list[str] = []

    @property
    def conn(self) -> Connection:
        if self._conn is None:
            raise ToolError(ErrorCategory.INTERNAL, "This tool has no OpenStack connection.")
        return cast(Connection, self._conn)

    @property
    def keystone(self) -> IdentityV3:
        """The Identity v3 proxy (v2 is gone from every supported release)."""
        proxy = self.conn.identity
        if not isinstance(proxy, IdentityV3):
            raise ToolError(ErrorCategory.UNSUPPORTED, "This server needs Identity API v3.")
        return proxy

    @property
    def glance(self) -> ImageV2:
        """The Image v2 proxy (v1 is gone from every supported release)."""
        proxy = self.conn.image
        if not isinstance(proxy, ImageV2):
            raise ToolError(ErrorCategory.UNSUPPORTED, "This server needs Image API v2.")
        return proxy

    @property
    def project_id(self) -> str | None:
        return self._project_id

    @property
    def profile(self) -> Any:
        if self.scope is None:
            raise ToolError(ErrorCategory.INTERNAL, "This tool has no scope.")
        return self.settings.profiles[self.scope.cloud]

    def scope_view(self) -> ScopeView | None:
        if self.scope is None:
            return None
        region = self.scope.region
        if region is None and self._conn is not None:
            # The region the connection actually uses (from clouds.yaml), not "unspecified".
            region = getattr(getattr(self._conn, "config", None), "region_name", None) or None
        return ScopeView(
            cloud=self.scope.cloud,
            region=region,
            project_id=self._project_id or self.scope.project_id,
        )

    def list_limit(self, requested: int | None) -> int:
        limits = self.settings.limits
        if requested is None:
            return limits.default_list_limit
        return max(1, min(requested, limits.max_list_limit))

    def accepted(self) -> None:
        """Mark the result as accepted by the API but not confirmed in its final state."""
        self.status = "accepted"

    def warn(self, message: str) -> None:
        self.warnings.append(message)


@dataclass
class CallOutcome:
    payload: dict[str, Any]
    is_error: bool
    text: str = field(default="")


class Approval(StrEnum):
    APPROVED = "approved"
    DECLINED = "declined"  # declined or cancelled by the human
    UNAVAILABLE = "unavailable"  # the client cannot ask the human


@dataclass(frozen=True, slots=True)
class ApprovalRequest:
    tool: str
    title: str
    risk: Risk
    scope: ExecutionScope
    arguments: Mapping[str, Any]
    token: str


Approver = Callable[[ApprovalRequest], Awaitable[Approval]]


class InputRequired(Exception):  # a control-flow signal, not an error
    """Raised by an Approver that must first send the client a question (MCP 2026-07-28).

    ``result`` is what the MCP layer returns; the client answers and repeats the call.
    """

    def __init__(self, result: Any) -> None:
        super().__init__("input required")
        self.result = result


class Executor:
    def __init__(
        self,
        settings: Settings,
        connections: ConnectionManager,
        policy: PolicyEngine,
        confirmations: ConfirmationManager,
        audit: AuditLog,
    ) -> None:
        self.settings = settings
        self.connections = connections
        self.policy = policy
        self.confirmations = confirmations
        self.audit = audit
        self._limiter = anyio.CapacityLimiter(settings.limits.worker_threads)
        self.rate = RateLimiter()

    async def call(
        self,
        spec: ToolSpec,
        arguments: Mapping[str, Any] | None,
        approver: Approver | None = None,
    ) -> CallOutcome:
        """Run one tool call.

        ``approver`` asks the human to approve a confirmed HIGH-risk call (MCP elicitation). It
        may raise InputRequired, which propagates so the MCP layer can return it to the client.
        """
        started = time.monotonic()
        raw = dict(arguments or {})
        scope: ExecutionScope | None = None
        ctx: ExecutionContext | None = None
        risk = spec.risk
        limits = self.settings.limits
        try:
            self.rate.acquire("calls", limits.max_calls_per_minute, "tool calls")
            args = self._validate(spec, raw)
            risk = spec.call_risk(args)
            if spec.uses_cloud:
                scope = resolve_scope(
                    self.settings,
                    getattr(args, "cloud", None),
                    getattr(args, "region", None),
                    getattr(args, "project", None),
                )
                self.policy.authorize(risk, scope.cloud)
            elif risk > Risk.READ:
                raise ToolError(ErrorCategory.INTERNAL, "write tools must use a cloud scope")

            canonical = args.model_dump(mode="json")
            dry_run = bool(getattr(args, "dry_run", False))
            token = getattr(args, "confirmation_token", None)

            needs_preview = risk > Risk.READ and (dry_run or (risk == Risk.HIGH and token is None))
            writes = ("writes", _require(scope).cloud) if risk > Risk.READ else None
            if writes and not needs_preview:
                # Refuse before asking the human or spending the token; count after approval,
                # so a call that first returns a question (2026-07-28) counts once.
                self.rate.check(writes, limits.max_writes_per_minute, "write calls")

            approval_notes: list[str] = []
            if risk == Risk.HIGH and token is not None and not dry_run:
                approval_notes = await self._approve(
                    spec, risk, canonical, _require(scope), token, approver
                )
            if writes and not needs_preview:
                self.rate.acquire(writes, limits.max_writes_per_minute, "write calls")

            ctx, result = await self._run(spec, args, scope, risk=risk, preview=needs_preview)
            ctx.warnings.extend(approval_notes)

            if needs_preview:
                if not isinstance(result, Preview):
                    raise ToolError(ErrorCategory.INTERNAL, "preview did not return a Preview")
                confirmation = None
                if risk == Risk.HIGH and not dry_run:
                    confirmation = Confirmation(
                        token=self.confirmations.issue(spec.name, canonical, _require(scope)),
                        expires_in_seconds=self.confirmations.ttl_seconds,
                        instructions=(
                            "Nothing has changed. Show this preview to the user. Only after "
                            "explicit approval, repeat the identical call with this "
                            "confirmation_token."
                        ),
                    )
                envelope = spec.result_model(
                    status="preview",
                    scope=ctx.scope_view(),
                    preview=result,
                    confirmation=confirmation,
                    warnings=ctx.warnings,
                )
                outcome_label = "previewed"
            else:
                status: Status = ctx.status or ("ok" if risk == Risk.READ else "completed")
                envelope = spec.result_model(
                    status=status, scope=ctx.scope_view(), data=result, warnings=ctx.warnings
                )
                outcome_label = "accepted" if status == "accepted" else "succeeded"

            payload = envelope.model_dump(mode="json")
            # Drop empty optional envelope members only; nested nulls stay (schema-required).
            for key in ("scope", "data", "preview", "confirmation"):
                if payload.get(key) is None:
                    payload.pop(key, None)
            text = self._serialize(payload)
            self._audit(spec, risk, raw, scope, ctx, outcome_label, started)
            return CallOutcome(payload=payload, is_error=False, text=text)
        except BaseException as exc:  # normalize everything except cancellation
            if isinstance(exc, anyio.get_cancelled_exc_class() | InputRequired):
                raise
            if ctx is None:
                ctx = getattr(exc, "_osmcp_context", None)
            error = normalize_exception(exc)
            if error.category == ErrorCategory.INTERNAL and not isinstance(exc, ToolError):
                log.exception("unexpected error in tool %s", spec.name)
            self._audit(
                spec,
                risk,
                raw,
                scope,
                ctx,
                "denied" if _is_denial(error) else "failed",
                started,
                error,
            )
            payload = {"error": error.to_dict()}
            view = ctx.scope_view() if ctx is not None else None
            if view is not None:
                payload["scope"] = view.model_dump()
            elif scope is not None:
                payload["scope"] = {
                    "cloud": scope.cloud,
                    "region": scope.region,
                    "project_id": scope.project_id,
                }
            return CallOutcome(payload=payload, is_error=True, text=json.dumps(payload))

    # ------------------------------------------------------------------ helpers

    async def _approve(
        self,
        spec: ToolSpec,
        risk: Risk,
        canonical: dict[str, Any],
        scope: ExecutionScope,
        token: str,
        approver: Approver | None,
    ) -> list[str]:
        """Check the token, ask the human where the client allows it, then spend the token."""
        handle = self.confirmations.check(token, spec.name, canonical, scope)
        decision = Approval.UNAVAILABLE
        if approver is not None:
            arguments = {k: v for k, v in canonical.items() if k not in EXCLUDED_ARGS}
            decision = await approver(
                ApprovalRequest(spec.name, spec.title, risk, scope, arguments, token)
            )
        if decision == Approval.DECLINED:
            self.confirmations.consume(handle)
            raise ToolError(
                ErrorCategory.CONFIRMATION_DECLINED,
                "The user did not approve the operation. Nothing was changed.",
            )
        if decision == Approval.UNAVAILABLE:
            if self.settings.profiles[scope.cloud].policy.require_elicitation:
                raise ToolError(
                    ErrorCategory.POLICY_DENIED,
                    "This cloud profile requires human approval through MCP elicitation, which "
                    "this client does not offer. Nothing was changed.",
                )
            self.confirmations.consume(handle)
            return [
                "Human approval was not requested: the client does not support elicitation, "
                "so approval relied on the client's tool-approval settings."
            ]
        self.confirmations.consume(handle)
        return []

    def _validate(self, spec: ToolSpec, raw: dict[str, Any]) -> BaseModel:
        try:
            return spec.input_model.model_validate(raw)
        except ValidationError as exc:
            problems = []
            for err in exc.errors(include_input=False, include_url=False):
                loc = ".".join(str(p) for p in err["loc"]) or "arguments"
                problems.append({"field": loc, "problem": err["msg"]})
            raise ToolError(
                ErrorCategory.INVALID_ARGUMENT,
                "The arguments do not match the tool's input schema.",
                details={"problems": problems[:20]},
            ) from None

    async def _run(
        self,
        spec: ToolSpec,
        args: BaseModel,
        scope: ExecutionScope | None,
        *,
        risk: Risk,
        preview: bool,
    ) -> tuple[ExecutionContext, BaseModel]:
        def work() -> tuple[ExecutionContext, BaseModel]:
            if scope is None:
                ctx = ExecutionContext(self.settings, None)
                return ctx, spec.handler(ctx, args)
            scoped = self.connections.get(scope)
            with scoped.semaphore:
                project_id = scoped.verify(scope)
                ctx = ExecutionContext(self.settings, scope, scoped.conn, project_id)
                try:
                    if preview:
                        fn = spec.preview or _generic_preview(spec, risk)
                        return ctx, fn(ctx, args)
                    return ctx, spec.handler(ctx, args)
                except Exception as exc:
                    # The error result and the audit event report the authenticated scope too.
                    exc._osmcp_context = ctx  # type: ignore[attr-defined]
                    raise

        timeout = self.settings.limits.call_timeout_seconds
        try:
            with anyio.fail_after(timeout):
                return await anyio.to_thread.run_sync(
                    work, limiter=self._limiter, abandon_on_cancel=True
                )
        except TimeoutError:
            message = f"The call did not finish within {timeout:.0f} seconds."
            if risk > Risk.READ and not preview:
                message += (
                    " The request may still complete in OpenStack; check the resource state "
                    "before retrying."
                )
            raise ToolError(ErrorCategory.TIMEOUT, message) from None

    def _serialize(self, payload: dict[str, Any]) -> str:
        text = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
        limit = self.settings.limits.max_response_bytes
        size = len(text.encode())
        if size > limit:
            raise ToolError(
                ErrorCategory.RESPONSE_TOO_LARGE,
                f"The result is {size} bytes, above the {limit}-byte limit. Use a smaller "
                "limit, filters, or fewer fields.",
            )
        return text

    def _audit(
        self,
        spec: ToolSpec,
        risk: Risk,
        raw: dict[str, Any],
        scope: ExecutionScope | None,
        ctx: ExecutionContext | None,
        outcome: str,
        started: float,
        error: ToolError | None = None,
    ) -> None:
        self.audit.record(
            tool=spec.name,
            risk=risk,
            scope=scope,
            outcome=outcome,
            argument_names=list(raw),
            targets=ctx.targets if ctx else None,
            category=error.category.value if error else None,
            request_id=error.request_id if error else None,
            duration_ms=int((time.monotonic() - started) * 1000),
        )


def _is_denial(error: ToolError) -> bool:
    return error.category in {
        ErrorCategory.POLICY_DENIED,
        ErrorCategory.SCOPE_DENIED,
        ErrorCategory.CONFIRMATION_INVALID,
        ErrorCategory.CONFIRMATION_DECLINED,
        ErrorCategory.FORBIDDEN,
    }


def _require(scope: ExecutionScope | None) -> ExecutionScope:
    if scope is None:
        raise ToolError(ErrorCategory.INTERNAL, "write tool without scope")
    return scope


def _generic_preview(spec: ToolSpec, risk: Risk) -> PreviewFn:
    def preview(ctx: ExecutionContext, args: BaseModel) -> Preview:
        return Preview(
            action=spec.name,
            risk=risk.label,
            consequences=[spec.description.strip().splitlines()[0]],
            notes=["Generic preview: arguments were validated; no OpenStack call was made."],
        )

    return preview
