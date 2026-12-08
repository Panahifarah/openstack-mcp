"""Risk levels and the policy engine.

The policy engine is the single place where the server decides whether a tool may be
registered and whether a call may run. OpenStack's own RBAC is always applied in addition.
"""

from __future__ import annotations

from enum import IntEnum
from typing import TYPE_CHECKING

from openstack_mcp.core.errors import ErrorCategory, ToolError

if TYPE_CHECKING:
    from openstack_mcp.config.settings import CloudProfile


class Risk(IntEnum):
    """Operation risk. Ordered: a policy allowing ``MEDIUM`` also allows ``LOW`` and ``READ``."""

    READ = 0
    LOW = 1
    MEDIUM = 2
    HIGH = 3

    @property
    def label(self) -> str:
        return self.name.lower()

    @classmethod
    def parse(cls, value: str | int | Risk) -> Risk:
        if isinstance(value, Risk):
            return value
        if isinstance(value, int):
            return cls(value)
        try:
            return cls[value.strip().upper()]
        except KeyError:
            raise ValueError(
                f"unknown risk level; expected one of {[r.label for r in cls]}"
            ) from None


RISK_DESCRIPTIONS: dict[Risk, str] = {
    Risk.READ: "Read-only inspection; no state change.",
    Risk.LOW: "Reversible, low-impact change (for example metadata or tags).",
    Risk.MEDIUM: "Creates or modifies infrastructure.",
    Risk.HIGH: "Destructive or disruptive; requires a preview and a confirmation token.",
}


class PolicyEngine:
    """Decides tool registration and per-call authorization from cloud profiles."""

    def __init__(self, profiles: dict[str, CloudProfile]) -> None:
        self._profiles = profiles

    def max_risk(self) -> Risk:
        """Highest risk allowed by any profile; tools above it are never registered."""
        return max(p.policy.effective_max_risk for p in self._profiles.values())

    def is_registrable(self, risk: Risk) -> bool:
        return risk <= self.max_risk()

    def authorize(self, risk: Risk, cloud: str) -> None:
        profile = self._profiles.get(cloud)
        if profile is None:
            raise ToolError(ErrorCategory.SCOPE_DENIED, f"Unknown cloud profile {cloud!r}.")
        allowed = profile.policy.effective_max_risk
        if risk > allowed:
            raise ToolError(
                ErrorCategory.POLICY_DENIED,
                f"This operation is {risk.label} risk; cloud profile {cloud!r} allows at most "
                f"{allowed.label}. An operator must change the server policy; do not retry.",
            )
