# Database (Trove)

Status: **Unit Tested** against mocked API responses with the real openstacksdk. **Not yet tested against a live
cloud**, and not enabled in the DevStack job. See [implementation status](../implementation-status.md).

- API: Database v1.
- Adapter: `src/openstack_mcp/services/database.py`; dedicated tools: `src/openstack_mcp/tools/extended.py`.
- Toolset name: `database`.

## Dedicated tools

| Tool | Risk | Backed by |
|---|---|---|
| `list_database_instances` | read | `database.instance` |

## Resources

Read with `list_resources` / `get_resource` (`resource` = the key below) or the dedicated tools.

| Resource | Description | Get by ID | Markers | Parent (`parent_id`) | Typical role | Filters |
|---|---|---|---|---|---|---|
| `database.database` | Databases (schemas) of one instance. | no | no | `instance_id` | reader | — |
| `database.flavor` | Flavors available for database instances. | yes | no | — | reader | — |
| `database.instance` | Database instances of the project. | yes | yes | — | reader | — |
| `database.user` | Database users of one instance. Passwords are never returned. | no | no | `instance_id` | reader | — |

## Operations

Run with `execute_service_operation` (`operation` = the key below, `params` = the parameters).

| Operation | Risk | Typical role | Parameters | Consequences shown in the preview |
|---|---|---|---|---|
| `database.instance.delete` | high | member | `instance_id` | Every database on the instance and its data are deleted. |

## Behaviour

- **No passwords.** Database users are returned with their name and database names only; users cannot be created,
  because a password would pass through the model's context.
- **Deleting an instance is high risk.** The preview counts its databases. Trove keeps backups.
- Trove lists only the token's project. Its instance records carry no project ID, so the ownership check relies on
  that scoping.

## Known limitations

- Not live tested. No instance creation, resize, restart, backups, configuration groups or replicas yet.
