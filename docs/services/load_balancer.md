# Load Balancer (Octavia)

Status: **Unit Tested** against mocked API responses with the real openstacksdk. **Not yet tested against a live
cloud**, and not enabled in the DevStack job yet. See [implementation status](../implementation-status.md).

- API: Load Balancer v2.
- Adapter: `src/openstack_mcp/services/load_balancer.py`; dedicated tools: `src/openstack_mcp/tools/extended.py`.
- Toolset name: `load_balancer`.

## Dedicated tools

| Tool | Risk | Backed by |
|---|---|---|
| `list_load_balancers`, `get_load_balancer` | read | `load-balancer.load_balancer` |

## Resources

Read with `list_resources` / `get_resource` (`resource` = the key below) or the dedicated tools.

| Resource | Description | Get by ID | Markers | Parent (`parent_id`) | Typical role | Filters |
|---|---|---|---|---|---|---|
| `load-balancer.health_monitor` | Health monitors of the project's pools. | yes | yes | — | reader | `name`, `provisioning_status`, `operating_status`, `pool_id` |
| `load-balancer.listener` | Listeners (protocol and port) of the project's load balancers. | yes | yes | — | reader | `name`, `provisioning_status`, `operating_status`, `load_balancer_id`, `protocol` |
| `load-balancer.load_balancer` | Load balancers of the project. | yes | yes | — | reader | `name`, `provisioning_status`, `operating_status` |
| `load-balancer.member` | Members (back-end addresses) of one pool. | yes | yes | `pool_id` | reader | `name`, `address` |
| `load-balancer.pool` | Back-end pools of the project's load balancers. | yes | yes | — | reader | `name`, `provisioning_status`, `operating_status`, `loadbalancer_id` |

## Operations

Run with `execute_service_operation` (`operation` = the key below, `params` = the parameters). There
are no dedicated write tools for this service, which keeps the tool listing small; `list_operations` describes each
one with its JSON Schema.

| Operation | Risk | Typical role | Parameters | Consequences shown in the preview |
|---|---|---|---|---|
| `load-balancer.health_monitor.create` | medium | member | `wait`, `pool_id`, `type`, `delay`, `timeout`, `max_retries`, `max_retries_down`, `http_method`, `url_path`, `expected_codes`, `name` | Members that fail the check are taken out of rotation. |
| `load-balancer.health_monitor.delete` | medium | member | `wait`, `health_monitor_id` | Unhealthy members keep receiving traffic. |
| `load-balancer.listener.create` | high | member | `wait`, `load_balancer_id`, `protocol`, `protocol_port`, `name`, `default_pool_id`, `connection_limit`, `allowed_cidrs` | Exposes the port on the VIP; with a floating IP or a public VIP, to the internet. |
| `load-balancer.listener.delete` | high | member | `wait`, `listener_id` | Traffic to this port stops. |
| `load-balancer.load_balancer.create` | medium | member | `wait`, `name`, `description`, `vip_subnet_id`, `vip_network_id`, `vip_address`, `flavor_id`, `availability_zone` | Creates a load balancer (with amphora VMs on the default provider) that consumes quota. |
| `load-balancer.load_balancer.delete` | high | member | `load_balancer_id`, `cascade`, `wait` | Traffic to the VIP stops. |
| `load-balancer.member.create` | medium | member | `wait`, `pool_id`, `address`, `protocol_port`, `subnet_id`, `weight`, `name`, `backup` | The pool starts sending traffic to this address once it is healthy. |
| `load-balancer.member.delete` | high | member | `wait`, `pool_id`, `member_id` | The pool stops sending traffic to this address. |
| `load-balancer.pool.create` | medium | member | `wait`, `protocol`, `lb_algorithm`, `listener_id`, `loadbalancer_id`, `name` | With listener_id, the listener sends its traffic to this pool. |
| `load-balancer.pool.delete` | high | member | `wait`, `pool_id` | Listeners that use it as default pool stop forwarding traffic. |

## Behaviour

- **Project boundary.** Octavia's default policy shows an admin every project's load balancers, so every listing sends
  the call's `project_id`. Reading or changing another project's load balancer, listener, pool, member or monitor
  gives `scope_denied` before any preview. A VIP may be placed on the project's own network or on a shared or
  external one; another project's private network is refused, and a VIP subnet must be on the VIP network when both
  are given. The same network rule applies to a member's `subnet_id`. A listener's `default_pool_id`, and a pool's
  `loadbalancer_id` given together with `listener_id`, must belong to the project.
- **Exposure.** Creating a listener opens a port on the VIP and is high risk. `allowed_cidrs` are validated.
- **Previews** of a load balancer deletion show its VIP, listener and pool counts, floating IPs that point at the VIP
  (up to `50+`), and what `cascade` deletes.
- **Waiting.** Octavia refuses changes while a load balancer is `PENDING_*`. With `wait=true`, an operation polls the
  load balancer until it is `ACTIVE` again (or `ERROR`, reported as `conflict`) within the wait timeout. Without it,
  results are `accepted`.

## Known limitations

- Not live tested. DevStack needs an amphora image for Octavia, which is too heavy for the current CI job.
- No L7 policies and rules, TLS certificate references (Barbican), flavors, availability zones, failover, quotas,
  statistics, or update operations yet.
