# Orchestration (Heat)

Status: **Unit Tested** against mocked API responses with the real openstacksdk. **Not yet tested against a live
cloud**, and not enabled in the DevStack job yet. See [implementation status](../implementation-status.md).

- API: Orchestration v1.
- Adapter: `src/openstack_mcp/services/orchestration.py`; dedicated tools: `src/openstack_mcp/tools/extended.py`.
- Toolset name: `orchestration`.

## Dedicated tools

| Tool | Risk | Backed by |
|---|---|---|
| `list_stacks`, `get_stack`, `list_stack_events` | read | `orchestration.stack`, `orchestration.stack_event` |

## Resources

Read with `list_resources` / `get_resource` (`resource` = the key below) or the dedicated tools.

| Resource | Description | Get by ID | Markers | Parent (`parent_id`) | Typical role | Filters |
|---|---|---|---|---|---|---|
| `orchestration.stack` | Heat stacks of the project (no parameters, templates or outputs). | yes | yes | — | reader | `name`, `status` |
| `orchestration.stack_event` | Events of one stack: what happened to which resource, and why it failed. | no | no | `stack_id` | reader | `resource_name`, `resource_status`, `sort_dir` |
| `orchestration.stack_resource` | Resources of one stack, with their physical IDs and status. | no | no | `stack_id` | reader | — |

## Operations

Run with `execute_service_operation` (`operation` = the key below, `params` = the parameters). There
are no dedicated write tools for this service, which keeps the tool listing small; `list_operations` describes each
one with its JSON Schema.

| Operation | Risk | Typical role | Parameters | Consequences shown in the preview |
|---|---|---|---|---|
| `orchestration.stack.check` | low | member | `stack_id` | — |
| `orchestration.stack.create` | high | member | `name`, `template`, `parameters`, `timeout_mins`, `rollback_on_failure`, `wait` | Creates every resource in the template with this project's credentials and quota. |
| `orchestration.stack.delete` | high | member | `stack_id`, `wait` | Every resource of the stack is deleted, including servers, volumes and their data, unless the template retains them. |
| `orchestration.stack.resume` | low | member | `stack_id` | — |
| `orchestration.stack.suspend` | medium | member | `stack_id` | Services in the stack become unavailable until it is resumed. |

## Behaviour

- **No secrets.** Stack parameters, environments, files, templates and outputs are never returned: they often hold
  passwords and keys. Stacks are fetched with `resolve_outputs=False`. openstacksdk 4.26.0's `get_stack` drops that
  flag, so the adapter calls `Stack.fetch` directly.
- **Templates are inline only.** `stack.create` takes the HOT template as text, at most 512 KiB. It refuses
  `template_url`, resource types that are URLs or template files, and `get_file`, all of which would make Heat read
  files or fetch URLs. YAML dates such as `heat_template_version: 2021-04-16` stay strings, as in Heat's own parser.
- **Previews.** Creating a stack is high risk. Its preview asks Heat to validate the template and lists the resources
  it creates by type. Deleting a stack lists its resources by type.
- **Waiting.** `stack.create` and `stack.delete` accept `wait` and poll until `*_COMPLETE` or `*_FAILED` (reported as
  `conflict` with Heat's reason). Suspend, resume and check return the current status.
- Heat lists only the token's project.

## Known limitations

- Not live tested. No stack update, preview of updates, snapshots, abandon or adopt, outputs, or template versions
  and resource type listings yet.
