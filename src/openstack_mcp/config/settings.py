"""Server settings and cloud profiles.

Settings come from an optional YAML file (``OPENSTACK_MCP_CONFIG``) and ``OPENSTACK_MCP_*``
environment variables, validated once at startup into frozen models. Cloud credentials are
never stored here: a profile only *references* a ``clouds.yaml`` entry (``os_cloud``) or the
standard ``OS_*`` environment variables, which openstacksdk reads itself.
"""

from __future__ import annotations

import os
import re
from collections.abc import Mapping
from pathlib import Path
from typing import Annotated, Any, Literal, Self

import yaml
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    SecretStr,
    ValidationError,
    field_validator,
    model_validator,
)

from openstack_mcp.security.policy import Risk

PROFILE_NAME_RE = r"^[a-z0-9][a-z0-9_-]{0,62}$"
# Keystone project IDs are 32 hex characters; some deployments use dashed UUIDs.
PROJECT_ID_RE = re.compile(r"^(?:[0-9a-f]{32}|[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12})$")
REGION_RE = r"^[A-Za-z0-9][A-Za-z0-9_.:-]{0,254}$"

KNOWN_TOOLSETS = frozenset(
    {
        "context",
        "generic",
        "identity",
        "compute",
        "network",
        "image",
        "block_storage",
        "placement",
        "load_balancer",
        "dns",
        "orchestration",
        "object_store",
        "key_manager",
        "shared_file_system",
        "baremetal",
        "container_infra",
        "database",
        "instance_ha",
        "accelerator",
        "workflow",
        "message",
        "alarm",
        "resource_optimization",
        "rating",
        "application_container",
        "reservation",
    }
)


class ConfigError(Exception):
    """Invalid configuration. Messages name settings, never their values."""


class _Frozen(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class PolicyConfig(_Frozen):
    """What a cloud profile allows. Defaults are read-only."""

    read_only: bool = True
    max_risk: Risk = Risk.READ
    allow_url_import: bool = Field(
        default=False,
        description="Allow operations that make a service fetch a caller-supplied URL "
        "(for example Glance web-download). Server-side request forgery risk.",
    )
    require_elicitation: bool = Field(
        default=False,
        description="Refuse high-risk operations unless the MCP client can ask the human "
        "through elicitation. Without it, approval depends on the client's tool-approval "
        "settings.",
    )

    @field_validator("max_risk", mode="before")
    @classmethod
    def _parse_risk(cls, value: Any) -> Risk:
        return Risk.parse(value)

    @model_validator(mode="after")
    def _consistent(self) -> Self:
        if self.read_only and self.max_risk > Risk.READ:
            raise ValueError("read_only is true but max_risk allows writes; set read_only: false")
        if not self.read_only and self.max_risk == Risk.READ:
            raise ValueError(
                "read_only is false but max_risk is read; set max_risk to low or higher"
            )
        return self

    @property
    def effective_max_risk(self) -> Risk:
        return Risk.READ if self.read_only else self.max_risk


class CloudProfile(_Frozen):
    """One OpenStack cloud the server may act on, and the limits that apply to it."""

    name: Annotated[str, Field(pattern=PROFILE_NAME_RE)]
    os_cloud: str | None = Field(
        default=None,
        description="Entry name in clouds.yaml. When unset, OS_* environment variables are used.",
    )
    regions: tuple[Annotated[str, Field(pattern=REGION_RE)], ...] = ()
    default_region: Annotated[str, Field(pattern=REGION_RE)] | None = None
    projects: tuple[str, ...] = Field(
        default=(),
        description="Allowed project IDs. The first one is the default. When empty, only the "
        "credential's own project is used.",
    )
    allow_insecure: bool = Field(
        default=False,
        description="Permit plain-HTTP auth URLs or disabled TLS verification. "
        "Never in production.",
    )
    api_timeout: Annotated[float, Field(gt=0, le=600)] = 60.0
    interface: Literal["public", "internal", "admin"] | None = None
    policy: PolicyConfig = PolicyConfig()

    @field_validator("projects")
    @classmethod
    def _project_ids(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        if len(value) > 100:
            raise ValueError("at most 100 projects may be allowed per profile")
        normalized = tuple(v.strip().lower() for v in value)
        for v in normalized:
            if not PROJECT_ID_RE.match(v):
                raise ValueError(
                    "projects must be Keystone project IDs (32 hex characters or UUID)"
                )
        if len(set(normalized)) != len(normalized):
            raise ValueError("projects contains duplicates")
        return normalized

    @model_validator(mode="after")
    def _region_consistency(self) -> Self:
        if self.default_region and self.regions and self.default_region not in self.regions:
            raise ValueError("default_region must be one of regions")
        return self

    @property
    def effective_default_region(self) -> str | None:
        if self.default_region:
            return self.default_region
        return self.regions[0] if self.regions else None

    @property
    def default_project(self) -> str | None:
        return self.projects[0] if self.projects else None


class LimitSettings(_Frozen):
    default_list_limit: Annotated[int, Field(ge=1, le=1000)] = 50
    max_list_limit: Annotated[int, Field(ge=1, le=5000)] = 500
    max_response_bytes: Annotated[int, Field(ge=4096, le=16 * 1024 * 1024)] = 512 * 1024
    call_timeout_seconds: Annotated[float, Field(gt=0, le=3600)] = 120.0
    worker_threads: Annotated[int, Field(ge=1, le=64)] = 8
    per_scope_concurrency: Annotated[int, Field(ge=1, le=32)] = 4
    wait_timeout_seconds: Annotated[float, Field(gt=0, le=3600)] = 600.0
    # Safety nets against runaway loops; 0 disables. Writes are executed LOW+ calls per cloud.
    max_calls_per_minute: Annotated[int, Field(ge=0, le=100_000)] = 600
    max_writes_per_minute: Annotated[int, Field(ge=0, le=10_000)] = 30

    @model_validator(mode="after")
    def _limits(self) -> Self:
        if self.default_list_limit > self.max_list_limit:
            raise ValueError("default_list_limit must not exceed max_list_limit")
        return self


class HttpSettings(_Frozen):
    host: str = "127.0.0.1"
    port: Annotated[int, Field(ge=1, le=65535)] = 8000
    path: Annotated[str, Field(pattern=r"^/[A-Za-z0-9/_-]*$")] = "/mcp"
    bearer_token: SecretStr | None = Field(
        default=None,
        description="Shared bearer token. Prefer OPENSTACK_MCP_HTTP_BEARER_TOKEN_FILE.",
    )
    allowed_hosts: tuple[str, ...] = ()
    allowed_origins: tuple[str, ...] = ()
    stateless: bool = True

    @property
    def is_loopback(self) -> bool:
        return self.host in {"127.0.0.1", "::1", "localhost"}


class Settings(_Frozen):
    clouds: tuple[CloudProfile, ...] = Field(min_length=1)
    default_cloud: str | None = None
    toolsets: frozenset[str] | None = None
    transport: Literal["stdio", "streamable-http"] = "stdio"
    http: HttpSettings = HttpSettings()
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "WARNING"
    limits: LimitSettings = LimitSettings()
    audit_file: Path | None = None
    audit_reads: bool = False
    confirmation_ttl_seconds: Annotated[int, Field(ge=30, le=3600)] = 300

    @field_validator("toolsets")
    @classmethod
    def _known_toolsets(cls, value: frozenset[str] | None) -> frozenset[str] | None:
        if value is not None:
            unknown = value - KNOWN_TOOLSETS
            if unknown:
                raise ValueError(
                    f"unknown toolsets {sorted(unknown)}; known: {sorted(KNOWN_TOOLSETS)}"
                )
        return value

    @model_validator(mode="after")
    def _clouds_and_http(self) -> Self:
        names = [c.name for c in self.clouds]
        if len(set(names)) != len(names):
            raise ValueError("cloud profile names must be unique")
        if self.default_cloud is not None and self.default_cloud not in names:
            raise ValueError("default_cloud must name a configured cloud profile")
        if (
            self.transport == "streamable-http"
            and not self.http.is_loopback
            and self.http.bearer_token is None
        ):
            raise ValueError(
                "Streamable HTTP on a non-loopback address requires a bearer token "
                "(OPENSTACK_MCP_HTTP_BEARER_TOKEN_FILE)"
            )
        return self

    @property
    def default_cloud_name(self) -> str:
        return self.default_cloud or self.clouds[0].name

    @property
    def profiles(self) -> dict[str, CloudProfile]:
        return {c.name: c for c in self.clouds}


# --------------------------------------------------------------------------- loading


def _split(value: str) -> list[str]:
    return [v.strip() for v in value.split(",") if v.strip()]


def _bool(name: str, value: str) -> bool:
    lowered = value.strip().lower()
    if lowered in {"1", "true", "yes", "on"}:
        return True
    if lowered in {"0", "false", "no", "off"}:
        return False
    raise ConfigError(f"{name} must be true or false")


def _read_secret_file(name: str, path: str) -> str:
    try:
        content = Path(path).read_text(encoding="utf-8").strip()
    except OSError as exc:
        raise ConfigError(f"{name}: cannot read the file ({exc.strerror})") from None
    if not content:
        raise ConfigError(f"{name}: the file is empty")
    return content


def _env_profile(env: Mapping[str, str]) -> dict[str, Any]:
    profile: dict[str, Any] = {"name": env.get("OPENSTACK_MCP_CLOUD_NAME", "default")}
    if "OS_CLOUD" in env:
        profile["os_cloud"] = env["OS_CLOUD"]
    if "OPENSTACK_MCP_REGIONS" in env:
        profile["regions"] = _split(env["OPENSTACK_MCP_REGIONS"])
    elif env.get("OS_REGION_NAME"):
        profile["regions"] = [env["OS_REGION_NAME"]]
    if "OPENSTACK_MCP_PROJECT_IDS" in env:
        profile["projects"] = _split(env["OPENSTACK_MCP_PROJECT_IDS"])
    if "OPENSTACK_MCP_ALLOW_INSECURE" in env:
        profile["allow_insecure"] = _bool(
            "OPENSTACK_MCP_ALLOW_INSECURE", env["OPENSTACK_MCP_ALLOW_INSECURE"]
        )
    if "OPENSTACK_MCP_API_TIMEOUT" in env:
        profile["api_timeout"] = env["OPENSTACK_MCP_API_TIMEOUT"]
    policy: dict[str, Any] = {}
    if "OPENSTACK_MCP_READ_ONLY" in env:
        policy["read_only"] = _bool("OPENSTACK_MCP_READ_ONLY", env["OPENSTACK_MCP_READ_ONLY"])
    if "OPENSTACK_MCP_MAX_RISK" in env:
        policy["max_risk"] = env["OPENSTACK_MCP_MAX_RISK"]
    if "OPENSTACK_MCP_ALLOW_URL_IMPORT" in env:
        policy["allow_url_import"] = _bool(
            "OPENSTACK_MCP_ALLOW_URL_IMPORT", env["OPENSTACK_MCP_ALLOW_URL_IMPORT"]
        )
    if "OPENSTACK_MCP_REQUIRE_ELICITATION" in env:
        policy["require_elicitation"] = _bool(
            "OPENSTACK_MCP_REQUIRE_ELICITATION", env["OPENSTACK_MCP_REQUIRE_ELICITATION"]
        )
    if policy:
        profile["policy"] = policy
    return profile


def _apply_server_env(data: dict[str, Any], env: Mapping[str, str]) -> None:
    if "OPENSTACK_MCP_TRANSPORT" in env:
        data["transport"] = env["OPENSTACK_MCP_TRANSPORT"]
    if "OPENSTACK_MCP_LOG_LEVEL" in env:
        data["log_level"] = env["OPENSTACK_MCP_LOG_LEVEL"].upper()
    if "OPENSTACK_MCP_TOOLSETS" in env:
        data["toolsets"] = _split(env["OPENSTACK_MCP_TOOLSETS"])
    if "OPENSTACK_MCP_DEFAULT_CLOUD" in env:
        data["default_cloud"] = env["OPENSTACK_MCP_DEFAULT_CLOUD"]
    if "OPENSTACK_MCP_AUDIT_FILE" in env:
        data["audit_file"] = env["OPENSTACK_MCP_AUDIT_FILE"]
    if "OPENSTACK_MCP_AUDIT_READS" in env:
        data["audit_reads"] = _bool("OPENSTACK_MCP_AUDIT_READS", env["OPENSTACK_MCP_AUDIT_READS"])
    http = dict(data.get("http") or {})
    for key, var in (
        ("host", "OPENSTACK_MCP_HTTP_HOST"),
        ("port", "OPENSTACK_MCP_HTTP_PORT"),
        ("path", "OPENSTACK_MCP_HTTP_PATH"),
    ):
        if var in env:
            http[key] = env[var]
    for key, var in (
        ("allowed_hosts", "OPENSTACK_MCP_HTTP_ALLOWED_HOSTS"),
        ("allowed_origins", "OPENSTACK_MCP_HTTP_ALLOWED_ORIGINS"),
    ):
        if var in env:
            http[key] = _split(env[var])
    if "OPENSTACK_MCP_HTTP_STATELESS" in env:
        http["stateless"] = _bool(
            "OPENSTACK_MCP_HTTP_STATELESS", env["OPENSTACK_MCP_HTTP_STATELESS"]
        )
    if "OPENSTACK_MCP_HTTP_BEARER_TOKEN_FILE" in env:
        http["bearer_token"] = _read_secret_file(
            "OPENSTACK_MCP_HTTP_BEARER_TOKEN_FILE", env["OPENSTACK_MCP_HTTP_BEARER_TOKEN_FILE"]
        )
    elif "OPENSTACK_MCP_HTTP_BEARER_TOKEN" in env:
        http["bearer_token"] = env["OPENSTACK_MCP_HTTP_BEARER_TOKEN"]
    if http:
        data["http"] = http
    limits = dict(data.get("limits") or {})
    for key in LimitSettings.model_fields:
        var = f"OPENSTACK_MCP_{key.upper()}"
        if var in env:
            limits[key] = env[var]
    if limits:
        data["limits"] = limits


def _describe(exc: ValidationError) -> str:
    lines = []
    for err in exc.errors():
        loc = ".".join(str(p) for p in err["loc"]) or "settings"
        # err["msg"] never contains the input value; err["input"] is deliberately not used.
        lines.append(f"  {loc}: {err['msg']}")
    return "invalid configuration:\n" + "\n".join(lines)


def load_settings(env: Mapping[str, str] | None = None) -> Settings:
    """Load settings from ``OPENSTACK_MCP_CONFIG`` (YAML) and environment variables."""
    env = os.environ if env is None else env
    data: dict[str, Any] = {}
    config_path = env.get("OPENSTACK_MCP_CONFIG")
    if config_path:
        try:
            raw = yaml.safe_load(Path(config_path).read_text(encoding="utf-8"))
        except OSError as exc:
            raise ConfigError(
                f"OPENSTACK_MCP_CONFIG: cannot read the file ({exc.strerror})"
            ) from None
        except yaml.YAMLError:
            raise ConfigError("OPENSTACK_MCP_CONFIG: the file is not valid YAML") from None
        if raw is None:
            raw = {}
        if not isinstance(raw, dict):
            raise ConfigError("OPENSTACK_MCP_CONFIG: the top level must be a mapping")
        data = raw
    if not data.get("clouds"):
        data["clouds"] = [_env_profile(env)]
    _apply_server_env(data, env)
    try:
        return Settings.model_validate(data)
    except ValidationError as exc:
        raise ConfigError(_describe(exc)) from None
