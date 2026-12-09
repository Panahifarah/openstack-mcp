# Resource optimization (Watcher)

Status: **Unit Tested** against mocked API responses with the real openstacksdk session. **Not yet tested against
a live cloud**, and not enabled in the DevStack job. See [implementation status](../implementation-status.md).

openstacksdk has no typed resources for this service, so the adapter uses **declared REST calls**: fixed paths in
code, typed values encoded into them, and an explicit major API version. See
[declared REST calls](README.md#declared-rest-calls).

- API: Watcher v1, microversion `infra-optim 1.0`.
- Adapter: `src/openstack_mcp/services/resource_optimization.py`. No dedicated tools; use the generic tools.
- Toolset name: `resource_optimization`.

## Resources

Read with `list_resources` / `get_resource` (`resource` = the key below).

| Resource | Description | Get by ID | Markers | Parent (`parent_id`) | Typical role | Filters |
|---|---|---|---|---|---|---|
| `resource-optimization.action` | Actions of action plans (migrations, state changes). | yes | yes | — | admin | `action_plan_uuid`, `audit_uuid` |
| `resource-optimization.action_plan` | Action plans produced by audits. | yes | yes | — | admin | `audit_uuid`, `strategy` |
| `resource-optimization.audit` | Optimization audits and their state. | yes | yes | — | admin | `goal`, `strategy` |
| `resource-optimization.audit_template` | Audit templates (goal and strategy). | yes | yes | — | admin | `goal`, `strategy` |
| `resource-optimization.goal` | Optimization goals. | yes | no | — | admin | — |
| `resource-optimization.strategy` | Strategies that reach goals. | yes | no | — | admin | `goal` |

## Operations

Run with `execute_service_operation` (`operation` = the key below, `params` = the parameters).

| Operation | Risk | Typical role | Parameters | Consequences shown in the preview |
|---|---|---|---|---|
| `resource-optimization.action_plan.cancel` | medium | admin | `action_plan_id` | Remaining actions of the plan do not run. |

## Behaviour

- Admin only by default policy.
- IDs are the UUIDs Watcher reports. Efficacy details, audit scopes and links are not returned.
- **Cancelling an action plan** (medium risk) sets `CANCELLED` for a recommended or pending plan and `CANCELLING` for
  a running one; actions already done are not undone. Other states are refused. Use `dry_run=true` to see the plan's
  state first.

## Known limitations

- Not live tested. No audit or audit template creation, no plan start, no deletion.
