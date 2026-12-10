"""Keystone (identity) adapter.

No operation accepts or returns a password or credential secret. Users are created without
a password; setting one is an out-of-band administrative task. Application credentials can be
listed and deleted but not created, because creation returns a secret into the model context.

When a cloud profile has a project allowlist, every operation that targets a project (role
grants, project updates and deletes) must target an allowlisted project.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from pydantic import Field

from openstack_mcp.core.errors import ErrorCategory, ToolError
from openstack_mcp.security.policy import Risk
from openstack_mcp.services.base import (
    REGISTRY,
    ActionResult,
    Args,
    OperationDescriptor,
    ResourceDescriptor,
    ResourceId,
    SdkModel,
    count_upto,
)
from openstack_mcp.tools.spec import Target

if TYPE_CHECKING:
    from openstack_mcp.core.execution import ExecutionContext

SERVICE = "identity"

# --------------------------------------------------------------------------- models


class Project(SdkModel):
    id: str
    name: str | None = None
    description: str | None = None
    domain_id: str | None = None
    parent_id: str | None = None
    is_enabled: bool | None = None
    is_domain: bool | None = None
    tags: list[str] | None = None


class User(SdkModel):
    id: str
    name: str | None = None
    description: str | None = None
    email: str | None = None
    domain_id: str | None = None
    default_project_id: str | None = None
    is_enabled: bool | None = None
    password_expires_at: str | None = None


class Group(SdkModel):
    id: str
    name: str | None = None
    description: str | None = None
    domain_id: str | None = None


class Role(SdkModel):
    id: str
    name: str | None = None
    description: str | None = None
    domain_id: str | None = None


class RoleAssignment(SdkModel):
    role: dict[str, Any] | None = None
    user: dict[str, Any] | None = None
    group: dict[str, Any] | None = None
    scope: dict[str, Any] | None = None


class Domain(SdkModel):
    id: str
    name: str | None = None
    description: str | None = None
    is_enabled: bool | None = None


class Region(SdkModel):
    id: str
    description: str | None = None
    parent_region_id: str | None = None


class Service(SdkModel):
    id: str
    name: str | None = None
    type: str | None = None
    description: str | None = None
    is_enabled: bool | None = None


class Endpoint(SdkModel):
    id: str
    service_id: str | None = None
    interface: str | None = None
    region_id: str | None = None
    url: str | None = None
    is_enabled: bool | None = None


class ApplicationCredential(SdkModel):
    id: str
    name: str | None = None
    description: str | None = None
    project_id: str | None = None
    expires_at: str | None = None
    unrestricted: bool | None = None
    roles: list[dict[str, Any]] | None = None


# --------------------------------------------------------------------------- filters


class NameDomainFilters(Args):
    name: str | None = Field(default=None, max_length=255)
    domain_id: ResourceId | None = None


class ProjectFilters(NameDomainFilters):
    parent_id: ResourceId | None = None
    is_enabled: bool | None = None
    tags: str | None = Field(default=None, max_length=255)


class UserFilters(NameDomainFilters):
    is_enabled: bool | None = None


class RoleAssignmentFilters(Args):
    user_id: ResourceId | None = None
    group_id: ResourceId | None = None
    role_id: ResourceId | None = None
    scope_project_id: ResourceId | None = None
    scope_domain_id: ResourceId | None = None
    effective: bool | None = Field(default=None, description="Expand group memberships.")
    include_names: bool | None = True


class EndpointFilters(Args):
    service_id: ResourceId | None = None
    interface: str | None = Field(default=None, pattern=r"^(public|internal|admin)$")
    region_id: ResourceId | None = None


class ServiceFilters(Args):
    type: str | None = Field(default=None, max_length=64)


# --------------------------------------------------------------------------- resources


REGISTRY.resource(
    ResourceDescriptor(
        SERVICE,
        "project",
        "Projects visible to the credential.",
        Project,
        list_fn=lambda ctx, q, p: ctx.keystone.projects(**q),
        get_fn=lambda ctx, i, p: ctx.keystone.get_project(i),
        filters=ProjectFilters,
    )
)
REGISTRY.resource(
    ResourceDescriptor(
        SERVICE,
        "user",
        "Users (no passwords or secrets).",
        User,
        list_fn=lambda ctx, q, p: ctx.keystone.users(**q),
        get_fn=lambda ctx, i, p: ctx.keystone.get_user(i),
        filters=UserFilters,
        typical_role="admin",
    )
)
REGISTRY.resource(
    ResourceDescriptor(
        SERVICE,
        "group",
        "User groups.",
        Group,
        list_fn=lambda ctx, q, p: ctx.keystone.groups(**q),
        get_fn=lambda ctx, i, p: ctx.keystone.get_group(i),
        filters=NameDomainFilters,
        typical_role="admin",
    )
)
REGISTRY.resource(
    ResourceDescriptor(
        SERVICE,
        "group_member",
        "Users in a group.",
        User,
        list_fn=lambda ctx, q, p: ctx.keystone.group_users(p or ""),
        parent="group_id",
        typical_role="admin",
    )
)
REGISTRY.resource(
    ResourceDescriptor(
        SERVICE,
        "role",
        "Roles.",
        Role,
        list_fn=lambda ctx, q, p: ctx.keystone.roles(**q),
        get_fn=lambda ctx, i, p: ctx.keystone.get_role(i),
        filters=NameDomainFilters,
    )
)
REGISTRY.resource(
    ResourceDescriptor(
        SERVICE,
        "role_assignment",
        "Role assignments (who has which role where).",
        RoleAssignment,
        list_fn=lambda ctx, q, p: ctx.keystone.role_assignments(**q),
        filters=RoleAssignmentFilters,
        typical_role="admin",
    )
)
REGISTRY.resource(
    ResourceDescriptor(
        SERVICE,
        "domain",
        "Identity domains.",
        Domain,
        list_fn=lambda ctx, q, p: ctx.keystone.domains(**q),
        get_fn=lambda ctx, i, p: ctx.keystone.get_domain(i),
        typical_role="admin",
    )
)
REGISTRY.resource(
    ResourceDescriptor(
        SERVICE,
        "region",
        "Regions.",
        Region,
        list_fn=lambda ctx, q, p: ctx.keystone.regions(**q),
        get_fn=lambda ctx, i, p: ctx.keystone.get_region(i),
    )
)
REGISTRY.resource(
    ResourceDescriptor(
        SERVICE,
        "service",
        "Catalog services (admin).",
        Service,
        list_fn=lambda ctx, q, p: ctx.keystone.services(**q),
        get_fn=lambda ctx, i, p: ctx.keystone.get_service(i),
        filters=ServiceFilters,
        typical_role="admin",
    )
)
REGISTRY.resource(
    ResourceDescriptor(
        SERVICE,
        "endpoint",
        "Catalog endpoints (admin).",
        Endpoint,
        list_fn=lambda ctx, q, p: ctx.keystone.endpoints(**q),
        get_fn=lambda ctx, i, p: ctx.keystone.get_endpoint(i),
        filters=EndpointFilters,
        typical_role="admin",
    )
)


def _current_user(ctx: ExecutionContext) -> str:
    user_id = ctx.conn.current_user_id
    if user_id is None:
        raise ToolError(ErrorCategory.UNAUTHENTICATED, "The credential has no user ID.")
    return user_id


REGISTRY.resource(
    ResourceDescriptor(
        SERVICE,
        "application_credential",
        "Application credentials of the current user (never their secrets).",
        ApplicationCredential,
        list_fn=lambda ctx, q, p: ctx.keystone.application_credentials(_current_user(ctx)),
        get_fn=lambda ctx, i, p: ctx.keystone.get_application_credential(_current_user(ctx), i),
    )
)

# --------------------------------------------------------------------------- operations


def _check_project_allowed(ctx: ExecutionContext, project_id: str) -> None:
    allowed = ctx.profile.projects
    if allowed and project_id.lower() not in allowed:
        raise ToolError(
            ErrorCategory.SCOPE_DENIED,
            "That project is outside this cloud profile's project allowlist.",
        )


class ProjectRef(Args):
    project_id: ResourceId


def _project_target(ctx: ExecutionContext, p: Any) -> Target:
    _check_project_allowed(ctx, p.project_id)
    project = ctx.keystone.get_project(p.project_id)
    return Target(type="project", id=project.id, name=project.name)


def _project_dependencies(ctx: ExecutionContext, p: Any) -> list[str]:
    deps = []
    project = ctx.keystone.get_project(p.project_id)
    if ctx.project_id and project.id == ctx.project_id:
        deps.append("this is the project the server itself is scoped to")
    children = count_upto(ctx.keystone.projects(parent_id=project.id))
    if children != "0":
        deps.append(f"{children} child project(s)")
    assignments = count_upto(ctx.keystone.role_assignments(scope_project_id=project.id))
    if assignments != "0":
        deps.append(f"{assignments} role assignment(s) on the project")
    deps.append(
        "resources in other services (servers, volumes, networks) are NOT deleted with the "
        "project and become orphaned"
    )
    return deps


def _result(op: str, rtype: str, obj: Any, **detail: Any) -> ActionResult:
    return ActionResult(
        operation=op,
        resource_type=rtype,
        resource_id=getattr(obj, "id", None) if obj is not None else detail.pop("id", None),
        resource_name=getattr(obj, "name", None) if obj is not None else None,
        final=True,
        detail=detail,
    )


class CreateProjectArgs(Args):
    name: str = Field(min_length=1, max_length=64)
    domain_id: ResourceId = "default"
    description: str | None = Field(default=None, max_length=255)
    parent_id: ResourceId | None = None
    tags: list[str] = Field(default_factory=list, max_length=32)


def _create_project(ctx: ExecutionContext, p: CreateProjectArgs) -> ActionResult:
    attrs = p.model_dump(exclude_none=True)
    if not attrs.get("tags"):
        attrs.pop("tags", None)
    project = ctx.keystone.create_project(**attrs)
    ctx.targets.append(project.id)
    return _result("identity.project.create", "identity.project", project)


class UpdateProjectArgs(ProjectRef):
    name: str | None = Field(default=None, min_length=1, max_length=64)
    description: str | None = Field(default=None, max_length=255)
    tags: list[str] | None = Field(default=None, max_length=32)


def _update_project(ctx: ExecutionContext, p: UpdateProjectArgs) -> ActionResult:
    attrs = p.model_dump(exclude_none=True, exclude={"project_id"})
    if not attrs:
        raise ToolError(ErrorCategory.INVALID_ARGUMENT, "Nothing to update.")
    project = ctx.keystone.update_project(p.project_id, **attrs)
    return _result("identity.project.update", "identity.project", project)


def _set_project_enabled(enabled: bool) -> Any:
    def run(ctx: ExecutionContext, p: ProjectRef) -> ActionResult:
        project = ctx.keystone.update_project(p.project_id, is_enabled=enabled)
        op = "enable" if enabled else "disable"
        return _result(f"identity.project.{op}", "identity.project", project)

    return run


def _delete_project(ctx: ExecutionContext, p: ProjectRef) -> ActionResult:
    ctx.keystone.delete_project(p.project_id, ignore_missing=False)
    return _result("identity.project.delete", "identity.project", None, id=p.project_id)


REGISTRY.operation(
    OperationDescriptor(
        SERVICE,
        "project",
        "create",
        "Create project",
        "Creates a project.",
        Risk.MEDIUM,
        CreateProjectArgs,
        _create_project,
        typical_role="admin",
    )
)
REGISTRY.operation(
    OperationDescriptor(
        SERVICE,
        "project",
        "update",
        "Update project",
        "Changes name, description or tags.",
        Risk.LOW,
        UpdateProjectArgs,
        _update_project,
        target=_project_target,
        typical_role="admin",
    )
)
REGISTRY.operation(
    OperationDescriptor(
        SERVICE,
        "project",
        "enable",
        "Enable project",
        "Re-enables a disabled project.",
        Risk.MEDIUM,
        ProjectRef,
        _set_project_enabled(True),
        target=_project_target,
        typical_role="admin",
    )
)
REGISTRY.operation(
    OperationDescriptor(
        SERVICE,
        "project",
        "disable",
        "Disable project",
        "Disables a project.",
        Risk.HIGH,
        ProjectRef,
        _set_project_enabled(False),
        target=_project_target,
        dependencies=_project_dependencies,
        typical_role="admin",
        consequences=("Tokens scoped to the project stop working; its users lose access to it.",),
    )
)
REGISTRY.operation(
    OperationDescriptor(
        SERVICE,
        "project",
        "delete",
        "Delete project",
        "Deletes a project.",
        Risk.HIGH,
        ProjectRef,
        _delete_project,
        target=_project_target,
        dependencies=_project_dependencies,
        typical_role="admin",
        consequences=(
            "Deletes the project and its role assignments in Keystone.",
            "Resources owned by the project in other services are not deleted and become orphaned.",
        ),
    )
)


class UserRef(Args):
    user_id: ResourceId


def _user_target(ctx: ExecutionContext, p: Any) -> Target:
    user = ctx.keystone.get_user(p.user_id)
    return Target(type="user", id=user.id, name=user.name)


def _is_server_user(ctx: ExecutionContext, user_id: str) -> bool:
    """Whether ``user_id`` names the user this server runs as, compared by the ID Keystone resolves.

    The argument is not compared as given: a backend may look IDs up case-insensitively.
    """
    current = ctx.conn.current_user_id
    return current is not None and ctx.keystone.get_user(user_id).id == current


def _user_dependencies(ctx: ExecutionContext, p: Any) -> list[str]:
    deps = []
    if _is_server_user(ctx, p.user_id):
        deps.append("this is the user the server itself authenticates as")
    assignments = count_upto(ctx.keystone.role_assignments(user_id=p.user_id))
    deps.append(f"{assignments} direct role assignment(s)")
    return deps


class CreateUserArgs(Args):
    name: str = Field(min_length=1, max_length=255)
    domain_id: ResourceId = "default"
    description: str | None = Field(default=None, max_length=255)
    email: str | None = Field(default=None, max_length=255)
    default_project_id: ResourceId | None = None
    enabled: bool = True


def _create_user(ctx: ExecutionContext, p: CreateUserArgs) -> ActionResult:
    attrs = p.model_dump(exclude_none=True, exclude={"enabled"})
    attrs["is_enabled"] = p.enabled
    user = ctx.keystone.create_user(**attrs)
    ctx.targets.append(user.id)
    return _result(
        "identity.user.create",
        "identity.user",
        user,
        note="Created without a password; set one out of band (not through this server).",
    )


class UpdateUserArgs(UserRef):
    description: str | None = Field(default=None, max_length=255)
    email: str | None = Field(default=None, max_length=255)
    default_project_id: ResourceId | None = None


def _update_user(ctx: ExecutionContext, p: UpdateUserArgs) -> ActionResult:
    attrs = p.model_dump(exclude_none=True, exclude={"user_id"})
    if not attrs:
        raise ToolError(ErrorCategory.INVALID_ARGUMENT, "Nothing to update.")
    user = ctx.keystone.update_user(p.user_id, **attrs)
    return _result("identity.user.update", "identity.user", user)


def _set_user_enabled(enabled: bool) -> Any:
    def run(ctx: ExecutionContext, p: UserRef) -> ActionResult:
        if not enabled and _is_server_user(ctx, p.user_id):
            raise ToolError(
                ErrorCategory.CONFLICT, "Refusing to disable the user this server runs as."
            )
        user = ctx.keystone.update_user(p.user_id, is_enabled=enabled)
        return _result(f"identity.user.{'enable' if enabled else 'disable'}", "identity.user", user)

    return run


def _delete_user(ctx: ExecutionContext, p: UserRef) -> ActionResult:
    if _is_server_user(ctx, p.user_id):
        raise ToolError(ErrorCategory.CONFLICT, "Refusing to delete the user this server runs as.")
    ctx.keystone.delete_user(p.user_id, ignore_missing=False)
    return _result("identity.user.delete", "identity.user", None, id=p.user_id)


REGISTRY.operation(
    OperationDescriptor(
        SERVICE,
        "user",
        "create",
        "Create user",
        "Creates a user without a password.",
        Risk.MEDIUM,
        CreateUserArgs,
        _create_user,
        typical_role="admin",
    )
)
REGISTRY.operation(
    OperationDescriptor(
        SERVICE,
        "user",
        "update",
        "Update user",
        "Changes description, email or default project.",
        Risk.LOW,
        UpdateUserArgs,
        _update_user,
        target=_user_target,
        typical_role="admin",
    )
)
REGISTRY.operation(
    OperationDescriptor(
        SERVICE,
        "user",
        "enable",
        "Enable user",
        "Re-enables a user.",
        Risk.MEDIUM,
        UserRef,
        _set_user_enabled(True),
        target=_user_target,
        typical_role="admin",
    )
)
REGISTRY.operation(
    OperationDescriptor(
        SERVICE,
        "user",
        "disable",
        "Disable user",
        "Disables a user.",
        Risk.HIGH,
        UserRef,
        _set_user_enabled(False),
        target=_user_target,
        dependencies=_user_dependencies,
        typical_role="admin",
        consequences=("The user can no longer authenticate; existing tokens are revoked.",),
    )
)
REGISTRY.operation(
    OperationDescriptor(
        SERVICE,
        "user",
        "delete",
        "Delete user",
        "Deletes a user.",
        Risk.HIGH,
        UserRef,
        _delete_user,
        target=_user_target,
        dependencies=_user_dependencies,
        typical_role="admin",
        consequences=(
            "Deletes the user, its role assignments and application credentials.",
            "Resources the user created are kept (they belong to projects).",
        ),
    )
)


class GroupRef(Args):
    group_id: ResourceId


def _group_target(ctx: ExecutionContext, p: Any) -> Target:
    group = ctx.keystone.get_group(p.group_id)
    return Target(type="group", id=group.id, name=group.name)


class CreateGroupArgs(Args):
    name: str = Field(min_length=1, max_length=64)
    domain_id: ResourceId = "default"
    description: str | None = Field(default=None, max_length=255)


def _create_group(ctx: ExecutionContext, p: CreateGroupArgs) -> ActionResult:
    group = ctx.keystone.create_group(**p.model_dump(exclude_none=True))
    ctx.targets.append(group.id)
    return _result("identity.group.create", "identity.group", group)


def _delete_group(ctx: ExecutionContext, p: GroupRef) -> ActionResult:
    ctx.keystone.delete_group(p.group_id, ignore_missing=False)
    return _result("identity.group.delete", "identity.group", None, id=p.group_id)


class GroupMemberArgs(GroupRef, UserRef):
    pass


def _add_member(ctx: ExecutionContext, p: GroupMemberArgs) -> ActionResult:
    ctx.keystone.add_user_to_group(p.user_id, p.group_id)
    return _result(
        "identity.group.add_user", "identity.group", None, id=p.group_id, user_id=p.user_id
    )


def _remove_member(ctx: ExecutionContext, p: GroupMemberArgs) -> ActionResult:
    ctx.keystone.remove_user_from_group(p.user_id, p.group_id)
    return _result(
        "identity.group.remove_user", "identity.group", None, id=p.group_id, user_id=p.user_id
    )


def _member_target(ctx: ExecutionContext, p: GroupMemberArgs) -> Target:
    group = ctx.keystone.get_group(p.group_id)
    user = ctx.keystone.get_user(p.user_id)
    return Target(
        type="group_membership", id=f"{group.id}:{user.id}", name=f"{user.name} in {group.name}"
    )


REGISTRY.operation(
    OperationDescriptor(
        SERVICE,
        "group",
        "create",
        "Create group",
        "Creates a user group.",
        Risk.LOW,
        CreateGroupArgs,
        _create_group,
        typical_role="admin",
    )
)
REGISTRY.operation(
    OperationDescriptor(
        SERVICE,
        "group",
        "delete",
        "Delete group",
        "Deletes a user group.",
        Risk.HIGH,
        GroupRef,
        _delete_group,
        target=_group_target,
        typical_role="admin",
        consequences=("Members lose every role granted through the group.",),
    )
)
REGISTRY.operation(
    OperationDescriptor(
        SERVICE,
        "group",
        "add_user",
        "Add user to group",
        "Adds a user to a group.",
        Risk.HIGH,
        GroupMemberArgs,
        _add_member,
        target=_member_target,
        typical_role="admin",
        consequences=("The user gains every role granted to the group.",),
    )
)
REGISTRY.operation(
    OperationDescriptor(
        SERVICE,
        "group",
        "remove_user",
        "Remove user from group",
        "Removes a user from a group.",
        Risk.HIGH,
        GroupMemberArgs,
        _remove_member,
        target=_member_target,
        typical_role="admin",
        consequences=("The user loses every role granted through the group.",),
    )
)


class RoleGrantArgs(Args):
    project_id: ResourceId
    role_id: ResourceId
    user_id: ResourceId | None = None
    group_id: ResourceId | None = None
    inherited: bool = Field(default=False, description="Also applies to subprojects.")

    def actor(self) -> tuple[str, str]:
        if (self.user_id is None) == (self.group_id is None):
            raise ToolError(
                ErrorCategory.INVALID_ARGUMENT, "Give exactly one of user_id or group_id."
            )
        return ("user", self.user_id) if self.user_id else ("group", self.group_id or "")


def _grant_target(ctx: ExecutionContext, p: RoleGrantArgs) -> Target:
    kind, actor_id = p.actor()
    _check_project_allowed(ctx, p.project_id)
    role = ctx.keystone.get_role(p.role_id)
    project = ctx.keystone.get_project(p.project_id)
    return Target(
        type="role_assignment",
        id=f"{kind}:{actor_id}:{role.id}:{project.id}",
        name=f"role {role.name} for {kind} {actor_id} on project {project.name}",
    )


def _grant(assign: bool) -> Any:
    def run(ctx: ExecutionContext, p: RoleGrantArgs) -> ActionResult:
        kind, actor_id = p.actor()
        identity = ctx.keystone
        if kind == "user":
            fn = (
                identity.assign_project_role_to_user
                if assign
                else identity.unassign_project_role_from_user
            )
            fn(p.project_id, actor_id, p.role_id, inherited=p.inherited)
        else:
            group_fn = (
                identity.assign_project_role_to_group
                if assign
                else identity.unassign_project_role_from_group
            )
            group_fn(p.project_id, actor_id, p.role_id, inherited=p.inherited)
        op = "grant" if assign else "revoke"
        return _result(
            f"identity.role.{op}",
            "identity.role_assignment",
            None,
            id=p.role_id,
            project_id=p.project_id,
            **{f"{kind}_id": actor_id},
        )

    return run


REGISTRY.operation(
    OperationDescriptor(
        SERVICE,
        "role",
        "grant",
        "Grant project role",
        "Grants a role on a project to a user or group.",
        Risk.HIGH,
        RoleGrantArgs,
        _grant(True),
        target=_grant_target,
        typical_role="admin",
        consequences=(
            "The user or group gains the role's permissions on the project immediately.",
        ),
    )
)
REGISTRY.operation(
    OperationDescriptor(
        SERVICE,
        "role",
        "revoke",
        "Revoke project role",
        "Removes a role on a project from a user or group.",
        Risk.HIGH,
        RoleGrantArgs,
        _grant(False),
        target=_grant_target,
        typical_role="admin",
        consequences=("The user or group loses the role's permissions; their tokens are revoked.",),
    )
)


class AppCredRef(Args):
    application_credential_id: ResourceId


def _appcred_target(ctx: ExecutionContext, p: AppCredRef) -> Target:
    cred = ctx.keystone.get_application_credential(_current_user(ctx), p.application_credential_id)
    return Target(type="application_credential", id=cred.id, name=cred.name)


def _delete_appcred(ctx: ExecutionContext, p: AppCredRef) -> ActionResult:
    ctx.keystone.delete_application_credential(
        _current_user(ctx), p.application_credential_id, ignore_missing=False
    )
    return _result(
        "identity.application_credential.delete",
        "identity.application_credential",
        None,
        id=p.application_credential_id,
    )


def _appcred_deps(ctx: ExecutionContext, p: AppCredRef) -> list[str]:
    # keystoneauth's v3 ApplicationCredential plugin keeps the ID on its auth method.
    methods = getattr(ctx.conn.session.auth, "auth_methods", None) or []
    if any(
        getattr(m, "application_credential_id", None) == p.application_credential_id
        for m in methods
    ):
        return ["this is the credential the server itself uses; the server will stop working"]
    return []


REGISTRY.operation(
    OperationDescriptor(
        SERVICE,
        "application_credential",
        "delete",
        "Delete application credential",
        "Deletes one of the current user's application credentials.",
        Risk.HIGH,
        AppCredRef,
        _delete_appcred,
        target=_appcred_target,
        dependencies=_appcred_deps,
        typical_role="reader",
        consequences=("Anything authenticating with this credential stops working immediately.",),
    )
)
