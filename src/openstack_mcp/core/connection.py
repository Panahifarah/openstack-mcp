"""OpenStack connection management.

One ``openstack.connection.Connection`` exists per (cloud, region) base, plus one per
explicitly requested project, created lazily under a lock. Credentials always come from
openstacksdk's own loader. After authentication, the token's project is checked against the
requested project, so a credential that cannot be rescoped (an application credential) is
never silently used in the wrong project.

All methods here may perform network I/O and must run in a worker thread.
"""

from __future__ import annotations

import logging
import os
import threading
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from openstack import connection as os_connection
from openstack.config import loader as os_loader

from openstack_mcp.config.settings import CloudProfile, Settings
from openstack_mcp.core.errors import ErrorCategory, ToolError
from openstack_mcp.core.scope import ExecutionScope

log = logging.getLogger(__name__)

ConnectionFactory = Callable[[CloudProfile, str | None], Any]


def _check_transport_security(profile: CloudProfile, config: dict[str, Any]) -> None:
    if profile.allow_insecure:
        return
    auth = config.get("auth") or {}
    auth_url = str(auth.get("auth_url") or "")
    if config.get("verify") is False or auth_url.lower().startswith("http://"):
        raise ToolError(
            ErrorCategory.NOT_CONFIGURED,
            f"Cloud profile {profile.name!r} uses plain HTTP or disables TLS verification. "
            "Configure TLS (cacert) or, for test clouds only, set allow_insecure.",
        )


def default_connection_factory(profile: CloudProfile, region: str | None) -> Any:
    """Build a Connection from clouds.yaml (``os_cloud``) or ``OS_*`` environment variables."""
    named = profile.os_cloud is not None
    # With a named cloud, OS_* credential variables must not override clouds.yaml, so
    # load_envvars is off. The file-location variables are still honoured explicitly.
    config_files = secure_files = None
    if named and os.environ.get("OS_CLIENT_CONFIG_FILE"):
        config_files = [os.environ["OS_CLIENT_CONFIG_FILE"], *os_loader.CONFIG_FILES]
    if named and os.environ.get("OS_CLIENT_SECURE_FILE"):
        secure_files = [os.environ["OS_CLIENT_SECURE_FILE"], *os_loader.SECURE_FILES]
    loader = os_loader.OpenStackConfig(
        config_files=config_files,
        secure_files=secure_files,
        load_yaml_config=named,
        load_envvars=not named,
    )
    options: dict[str, Any] = {"api_timeout": profile.api_timeout}
    if region:
        options["region_name"] = region
    if profile.interface:
        options["interface"] = profile.interface
    cloud_region = loader.get_one(cloud=profile.os_cloud, **options)
    _check_transport_security(profile, cloud_region.config)
    return os_connection.Connection(config=cloud_region)


@dataclass
class ScopedConnection:
    """A connection bound to one scope, with a concurrency limit and the verified project."""

    conn: Any
    semaphore: threading.BoundedSemaphore
    project_id: str | None = None
    _verify_lock: threading.Lock = field(default_factory=threading.Lock)

    def verify(self, scope: ExecutionScope) -> str | None:
        """Authenticate (if needed) and check that the token's project matches the scope."""
        with self._verify_lock:
            if self.project_id is not None:
                return self.project_id
            actual: str | None = self.conn.current_project_id
            if scope.project_id is not None and actual != scope.project_id:
                raise ToolError(
                    ErrorCategory.SCOPE_DENIED,
                    "The credential could not be scoped to the requested project (application "
                    "credentials are bound to their own project). The call was not made.",
                )
            self.project_id = actual
            return actual


class ConnectionManager:
    def __init__(
        self,
        settings: Settings,
        factory: ConnectionFactory = default_connection_factory,
    ) -> None:
        self._settings = settings
        self._factory = factory
        self._lock = threading.Lock()
        self._base: dict[tuple[str, str | None], Any] = {}
        self._scoped: dict[tuple[str, str | None, str | None], ScopedConnection] = {}

    def get(self, scope: ExecutionScope) -> ScopedConnection:
        key = scope.key()
        with self._lock:
            existing = self._scoped.get(key)
            if existing is not None:
                return existing
            profile = self._settings.profiles[scope.cloud]
            base_key = (scope.cloud, scope.region)
            base = self._base.get(base_key)
            if base is None:
                base = self._factory(profile, scope.region)
                self._base[base_key] = base
            conn = (
                base if scope.project_id is None else base.connect_as(project_id=scope.project_id)
            )
            scoped = ScopedConnection(
                conn=conn,
                semaphore=threading.BoundedSemaphore(self._settings.limits.per_scope_concurrency),
            )
            self._scoped[key] = scoped
            return scoped

    def close_all(self) -> None:
        with self._lock:
            seen: set[int] = set()
            for item in [*self._base.values(), *(s.conn for s in self._scoped.values())]:
                if id(item) in seen:
                    continue
                seen.add(id(item))
                try:
                    item.close()
                except Exception:
                    log.debug("error closing connection", exc_info=True)
            self._base.clear()
            self._scoped.clear()
