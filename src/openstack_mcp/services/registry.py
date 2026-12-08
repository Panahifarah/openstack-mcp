"""What this server implements per OpenStack service.

Implementation levels are computed from what adapters actually registered, so capability
reports cannot claim more than the code does.
"""

from __future__ import annotations

from collections import defaultdict
from enum import StrEnum

from openstack_mcp.services.catalog import BY_TYPE, SdkSupport


class SupportLevel(StrEnum):
    SUPPORTED = "supported"  # reads and actions registered
    PARTIAL = "partial"  # reads only, or a subset
    ADAPTER_ONLY = "adapter_only"  # declared REST operations only
    NOT_IMPLEMENTED = "not_implemented"


class ImplementationRegistry:
    def __init__(self) -> None:
        self._reads: dict[str, set[str]] = defaultdict(set)
        self._actions: dict[str, set[str]] = defaultdict(set)
        self._declared_rest: dict[str, set[str]] = defaultdict(set)

    def add_read(self, service_type: str, resource: str) -> None:
        self._reads[service_type].add(resource)

    def add_action(self, service_type: str, operation: str, *, declared_rest: bool = False) -> None:
        self._actions[service_type].add(operation)
        if declared_rest:
            self._declared_rest[service_type].add(operation)

    def level(self, service_type: str) -> SupportLevel:
        reads = self._reads.get(service_type, set())
        actions = self._actions.get(service_type, set())
        if not reads and not actions:
            return SupportLevel.NOT_IMPLEMENTED
        info = BY_TYPE.get(service_type)
        if info is not None and info.sdk == SdkSupport.ADAPTER:
            return SupportLevel.ADAPTER_ONLY
        if reads and actions:
            return SupportLevel.SUPPORTED
        return SupportLevel.PARTIAL

    def resources(self, service_type: str) -> list[str]:
        return sorted(self._reads.get(service_type, set()))

    def operations(self, service_type: str) -> list[str]:
        return sorted(self._actions.get(service_type, set()))


IMPLEMENTATION = ImplementationRegistry()
