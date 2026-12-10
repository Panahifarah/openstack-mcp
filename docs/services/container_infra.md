# Container Infrastructure (Magnum)

Status: **Unit Tested** against mocked API responses with the real openstacksdk. **Not yet tested against a live
cloud**, and not enabled in the DevStack job yet. See [implementation status](../implementation-status.md).

- API: Container Infrastructure Management v1.
- Adapter: `src/openstack_mcp/services/container_infra.py`; dedicated tools: `src/openstack_mcp/tools/extended.py`.
- Toolset name: `container_infra`.

## Dedicated tools

| Tool | Risk | Backed by |
|---|---|---|
| `list_coe_clusters` | read | `container-infrastructure-management.cluster` |

## Resources

Read with `list_resources` / `get_resource` (`resource` = the key below) or the dedicated tools.

| Resource | Description | Get by ID | Markers | Parent (`parent_id`) | Typical role | Filters |
|---|---|---|---|---|---|---|
| `container-infrastructure-management.cluster` | Container clusters (for example Kubernetes) of the project. | yes | yes | — | reader | — |
| `container-infrastructure-management.cluster_template` | Cluster templates available to the project. Proxy settings are not returned. | yes | yes | — | reader | — |

## Operations

Run with `execute_service_operation` (`operation` = the key below, `params` = the parameters). There
are no dedicated write tools for this service, which keeps the tool listing small; `list_operations` describes each
one with its JSON Schema.

| Operation | Risk | Typical role | Parameters | Consequences shown in the preview |
|---|---|---|---|---|
| `container-infrastructure-management.cluster.create` | medium | member | `name`, `cluster_template_id`, `master_count`, `node_count`, `keypair`, `flavor_id`, `master_flavor_id`, `create_timeout` | Creates servers, volumes, networks and load balancers that consume quota. |
| `container-infrastructure-management.cluster.delete` | high | member | `cluster_id` | Every node, volume and load balancer of the cluster is deleted, with the workloads and their data. |
| `container-infrastructure-management.cluster.resize` | high | member | `cluster_id`, `node_count` | Shrinking deletes worker nodes chosen by Magnum. |

## Behaviour

- **No credentials.** Cluster templates' `http_proxy`, `https_proxy` and `no_proxy`, and clusters' `discovery_url`,
  are not returned. Kubeconfigs and cluster certificates are not offered.
- **Shrinking is flagged.** `cluster.resize` is high risk; when it reduces the node count, the preview starts with a
  warning that workers and their local data are removed. Resizing to the current count is refused. The result
  reports the new and the previous node count.
- Create, resize and delete return `accepted`; Magnum builds and changes clusters through Heat stacks.
- Magnum lists only the token's project. Another project's cluster gives `scope_denied`.

## Known limitations

- Not live tested. No cluster template management, node groups, upgrades, certificate rotation or quotas yet.
