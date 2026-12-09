"""Execution scope: which cloud, region and project a tool call acts on.

Scope is resolved explicitly from tool arguments and profile defaults, validated against the
profile's allowlists, and returned in every result. It is never switched implicitly.
"""

from __future__ import annotations

from dataclasses import dataclass

from pydantic import BaseModel, ConfigDict, Field

from openstack_mcp.config.settings import CloudProfile, Settings
from openstack_mcp.core.errors import ErrorCategory, ToolError


@dataclass(frozen=True, slots=True)
class ExecutionScope:
    """A fully resolved scope. ``project_id`` None means the credential's own project."""

    cloud: str
    region: str | None
    project_id: str | None

    def key(self) -> tuple[str, str | None, str | None]:
        return (self.cloud, self.region, self.project_id)


class ScopeView(BaseModel):
    """The scope as reported to clients, after authentication filled in the project."""

    model_config = ConfigDict(frozen=True)

    cloud: str = Field(description="Cloud profile name.")
    region: str | None = Field(
        description="Region the call used (from the profile or clouds.yaml); null if none is named."
    )
    project_id: str | None = Field(description="Project the call ran in.")


class ScopeArgs(BaseModel):
    """Common optional arguments of every tool that talks to OpenStack.

    The JSON Schema enums for these fields are filled in from the configured allowlists when
    tools are listed.
    """

    model_config = ConfigDict(extra="forbid")

    cloud: str | None = Field(
        default=None, description="Cloud profile. Omit to use the server's default cloud."
    )
    region: str | None = Field(
        default=None, description="Region. Omit to use the cloud profile's default region."
    )
    project: str | None = Field(
        default=None,
        description="Project ID. Omit to use the cloud profile's default project.",
    )


def resolve_scope(
    settings: Settings,
    cloud: str | None,
    region: str | None,
    project: str | None,
) -> ExecutionScope:
    profiles = settings.profiles
    cloud_name = cloud or settings.default_cloud_name
    profile: CloudProfile | None = profiles.get(cloud_name)
    if profile is None:
        raise ToolError(
            ErrorCategory.SCOPE_DENIED,
            f"Cloud {cloud_name!r} is not configured. Configured clouds: {sorted(profiles)}.",
        )

    if region is None:
        resolved_region = profile.effective_default_region
    elif profile.regions and region not in profile.regions:
        raise ToolError(
            ErrorCategory.SCOPE_DENIED,
            f"Region {region!r} is not allowed for cloud {cloud_name!r}. "
            f"Allowed: {list(profile.regions)}.",
        )
    elif not profile.regions:
        raise ToolError(
            ErrorCategory.SCOPE_DENIED,
            f"Cloud {cloud_name!r} does not allow choosing a region; omit the region argument.",
        )
    else:
        resolved_region = region

    if project is None:
        resolved_project = profile.default_project
    else:
        normalized = project.strip().lower()
        if not profile.projects:
            raise ToolError(
                ErrorCategory.SCOPE_DENIED,
                f"Cloud {cloud_name!r} does not allow choosing a project; "
                "omit the project argument.",
            )
        if normalized not in profile.projects:
            raise ToolError(
                ErrorCategory.SCOPE_DENIED,
                f"Project {project!r} is not in the allowlist for cloud {cloud_name!r}.",
            )
        resolved_project = normalized

    return ExecutionScope(cloud=cloud_name, region=resolved_region, project_id=resolved_project)
