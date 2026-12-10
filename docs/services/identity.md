# Identity (Keystone)

Status: **Unit Tested** against mocked Keystone responses with the real openstacksdk. **Not yet tested against a
live Keystone.** See [implementation status](../implementation-status.md).

- API: Identity v3.
- Adapter: `src/openstack_mcp/services/identity.py`; tools: `src/openstack_mcp/tools/identity.py`.
- Toolset name: `identity`.

## Dedicated tools

| Tool | Risk | Backed by |
|---|---|---|
| `list_projects`, `get_project` | read | `identity.project` |
| `list_users` | read | `identity.user` |
| `list_role_assignments` | read | `identity.role_assignment` |
| `grant_project_role`, `revoke_project_role` | high | `identity.role.grant`, `identity.role.revoke` |

## Resources

Read with `list_resources` / `get_resource` (`resource` = the key below) or the dedicated tools.

| Resource | Description | Get by ID | Markers | Parent (`parent_id`) | Typical role | Filters |
|---|---|---|---|---|---|---|
| `identity.application_credential` | Application credentials of the current user (never their secrets). | yes | no | — | reader | — |
| `identity.domain` | Identity domains. | yes | no | — | admin | — |
| `identity.endpoint` | Catalog endpoints (admin). | yes | no | — | admin | `service_id`, `interface`, `region_id` |
| `identity.group` | User groups. | yes | no | — | admin | `name`, `domain_id` |
| `identity.group_member` | Users in a group. | no | no | `group_id` | admin | — |
| `identity.project` | Projects visible to the credential. | yes | no | — | reader | `name`, `domain_id`, `parent_id`, `is_enabled`, `tags` |
| `identity.region` | Regions. | yes | no | — | reader | — |
| `identity.role` | Roles. | yes | no | — | reader | `name`, `domain_id` |
| `identity.role_assignment` | Role assignments (who has which role where). | no | no | — | admin | `user_id`, `group_id`, `role_id`, `scope_project_id`, `scope_domain_id`, `effective`, `include_names` |
| `identity.service` | Catalog services (admin). | yes | no | — | admin | `type` |
| `identity.user` | Users (no passwords or secrets). | yes | no | — | admin | `name`, `domain_id`, `is_enabled` |

## Operations

Run with `execute_service_operation` (`operation` = the key below, `params` = the parameters) or the dedicated tools.

| Operation | Risk | Typical role | Parameters | Consequences shown in the preview |
|---|---|---|---|---|
| `identity.application_credential.delete` | high | reader | `application_credential_id` | Anything authenticating with this credential stops working immediately. |
| `identity.group.add_user` | high | admin | `user_id`, `group_id` | The user gains every role granted to the group. |
| `identity.group.create` | low | admin | `name`, `domain_id`, `description` | Creates a user group. |
| `identity.group.delete` | high | admin | `group_id` | Members lose every role granted through the group. |
| `identity.group.remove_user` | high | admin | `user_id`, `group_id` | The user loses every role granted through the group. |
| `identity.project.create` | medium | admin | `name`, `domain_id`, `description`, `parent_id`, `tags` | Creates a project. |
| `identity.project.delete` | high | admin | `project_id` | Deletes the project and its role assignments in Keystone. Resources owned by the project in other services are not deleted and become orphaned. |
| `identity.project.disable` | high | admin | `project_id` | Tokens scoped to the project stop working; its users lose access to it. |
| `identity.project.enable` | medium | admin | `project_id` | Re-enables a disabled project. |
| `identity.project.update` | low | admin | `project_id`, `name`, `description`, `tags` | Changes name, description or tags. |
| `identity.role.grant` | high | admin | `project_id`, `role_id`, `user_id`, `group_id`, `inherited` | The user or group gains the role's permissions on the project immediately. |
| `identity.role.revoke` | high | admin | `project_id`, `role_id`, `user_id`, `group_id`, `inherited` | The user or group loses the role's permissions; their tokens are revoked. |
| `identity.user.create` | medium | admin | `name`, `domain_id`, `description`, `email`, `default_project_id`, `enabled` | Creates a user without a password. |
| `identity.user.delete` | high | admin | `user_id` | Deletes the user, its role assignments and application credentials. Resources the user created are kept (they belong to projects). |
| `identity.user.disable` | high | admin | `user_id` | The user can no longer authenticate; existing tokens are revoked. |
| `identity.user.enable` | medium | admin | `user_id` | Re-enables a user. |
| `identity.user.update` | low | admin | `user_id`, `description`, `email`, `default_project_id` | Changes description, email or default project. |

## Behaviour

- **No secrets in or out.** No parameter accepts a password or secret, and no output contains one.
  - Users are created without a password; set it out of band.
  - Application credentials can be listed and deleted but not created, because creation returns a secret into the
    model's context.
- **Project allowlist.** When the cloud profile lists `projects`, role grants and revokes, and project update,
  enable, disable and delete, must target a listed project; otherwise `scope_denied`.
- **Self-protection.**
  - Disabling or deleting the user the server runs as is refused with `conflict`. The user is compared by the ID
    Keystone resolves, not by the argument as given, because a backend may look IDs up case-insensitively.
  - The preview warns when a project, user or application credential is the one the server itself uses.
- **Project deletion** previews child projects and role assignments, and states that resources in other services
  are not deleted. Previews count at most 50 of each (`50+`).
- Keystone listings do not support markers. They are bounded by `limit`; Keystone's own `list_limit` may also
  truncate them.

## Known limitations

- Live tested only for argument-free reads and scope with a member credential (2026-12-09); the operations are
  unit tested against mocked responses.
- Domain and system role assignments, domain create and delete, and credential management are not implemented.
- Role grants work on projects only.
