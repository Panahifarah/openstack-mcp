# Workflow (Mistral)

Status: **Unit Tested** against mocked API responses with the real openstacksdk. **Not yet tested against a live
cloud**, and not enabled in the DevStack job. See [implementation status](../implementation-status.md).

- API: Workflow v2.
- Adapter: `src/openstack_mcp/services/workflow.py`; dedicated tools: `src/openstack_mcp/tools/extended.py`.
- Toolset name: `workflow`.

## Dedicated tools

| Tool | Risk | Backed by |
|---|---|---|
| `list_workflow_executions` | read | `workflow.execution` |

## Resources

Read with `list_resources` / `get_resource` (`resource` = the key below) or the dedicated tools.

| Resource | Description | Get by ID | Markers | Parent (`parent_id`) | Typical role | Filters |
|---|---|---|---|---|---|---|
| `workflow.cron_trigger` | Scheduled workflow triggers of the project. | yes | yes | — | reader | `name`, `workflow_name` |
| `workflow.execution` | Workflow executions with status and error information (no inputs or outputs). | yes | yes | — | reader | — |
| `workflow.workflow` | Workflow definitions (names and tags only). | yes | yes | — | reader | — |

## Operations

None: this adapter is read-only.

## Behaviour

- Read-only.
- **No secrets.** Workflow definitions, execution inputs, outputs and parameters, and cron trigger inputs are never
  returned: they often carry credentials passed between tasks. Status and error information is returned.
- **Project scope.** Mistral returns any project's execution to an admin, by ID and in the list without
  `all_projects`. Executions carry `project_id` (now also returned); `get_resource` refuses another project's
  execution and lists drop other projects' rows with a warning. Workflows and cron triggers were already checked the
  same way. Source: Mistral master, `db/v2/sqlalchemy/api.py` `_get_db_object_by_id`, `utils/rest_utils.py`
  `get_all`; not checked against a live Mistral.

## Known limitations

- Not live tested. No workflow or cron trigger management and no execution start or cancel.
