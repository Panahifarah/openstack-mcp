# Network (Neutron)

Status: **Unit Tested** against mocked API responses with the real openstacksdk. **Not yet tested against a live
cloud.** See [implementation status](../implementation-status.md).

- API: Networking v2.0 with the extensions the cloud enables.
- Adapter: `src/openstack_mcp/services/network.py`; dedicated tools: `src/openstack_mcp/tools/services.py`.
- Toolset name: `network`.

## Dedicated tools

| Tool | Risk | Backed by |
|---|---|---|
| `list_networks`, `get_network`, `list_subnets`, `list_ports`, `list_routers`, `list_floating_ips`, `list_security_groups` | read | the resources below |
| `create_network`, `create_floating_ip` | medium | `network.network.create`, `network.floating_ip.create` |
| `associate_floating_ip`, `disassociate_floating_ip` | high | `network.floating_ip.associate`, `.disassociate` |
| `create_security_group_rule`, `delete_security_group_rule` | high | `network.security_group_rule.create`, `.delete` |

## Resources

Read with `list_resources` / `get_resource` (`resource` = the key below) or the dedicated tools.

| Resource | Description | Get by ID | Markers | Parent (`parent_id`) | Typical role | Filters |
|---|---|---|---|---|---|---|
| `network.agent` | Neutron agents (admin). | no | no | — | admin | `agent_type`, `host`, `is_alive` |
| `network.floating_ip` | Floating IPs of the project. | yes | yes | — | reader | `floating_ip_address`, `port_id`, `floating_network_id`, `status` |
| `network.ip_availability` | IP address usage per network (admin). | yes | no | — | admin | — |
| `network.network` | Networks: the project's own, shared, or external. | yes | yes | — | reader | `visibility`, `name`, `status`, `tags` |
| `network.port` | Ports of the project. | yes | yes | — | reader | `network_id`, `device_id`, `device_owner`, `status`, `name`, `mac_address` |
| `network.router` | Routers of the project. | yes | yes | — | reader | `name` |
| `network.security_group` | Security groups of the project, with their rules. | yes | yes | — | reader | `name` |
| `network.security_group_rule` | Security group rules of the project. | yes | yes | — | reader | `security_group_id`, `direction`, `protocol` |
| `network.subnet` | Subnets of the project, or of one network. | yes | yes | — | reader | `network_id`, `name`, `ip_version`, `cidr` |

## Operations

Run with `execute_service_operation` (`operation` = the key below, `params` = the parameters) or the dedicated tools.

| Operation | Risk | Typical role | Parameters | Consequences shown in the preview |
|---|---|---|---|---|
| `network.floating_ip.associate` | high | member | `floating_ip_id`, `port_id`, `fixed_ip_address` | The port becomes reachable from the external network, subject to its security groups. A previous association is replaced. |
| `network.floating_ip.create` | medium | member | `floating_network_id`, `port_id`, `description` | Allocates a public address (quota, often billed). With port_id the port becomes reachable from outside, subject to its security groups. |
| `network.floating_ip.delete` | high | member | `floating_ip_id` | The address is released; getting the same address back is not guaranteed. |
| `network.floating_ip.disassociate` | high | member | `floating_ip_id` | External access through this address stops immediately. |
| `network.network.create` | medium | member | `name`, `description`, `is_port_security_enabled`, `mtu`, `tags` | Creates a project network. |
| `network.network.delete` | high | member | `network_id` | Deletes the network and its subnets. Neutron refuses while ports other than DHCP and router ports remain. |
| `network.port.create` | medium | member | `network_id`, `name`, `subnet_id`, `ip_address`, `security_group_ids`, `description` | Creates a port on a network. |
| `network.port.delete` | high | member | `port_id` | A server using the port loses that network interface immediately. |
| `network.router.add_interface` | medium | member | `router_id`, `subnet_id` | The subnet becomes routable; with a gateway, it can reach external networks. |
| `network.router.clear_gateway` | high | member | `router_id` | Outbound access and floating IPs behind the router stop working. |
| `network.router.create` | medium | member | `name`, `external_network_id`, `description` | Creates a router; with a gateway it consumes an external IP address. |
| `network.router.delete` | high | member | `router_id` | Neutron refuses while interfaces remain; remove them first. |
| `network.router.remove_interface` | high | member | `router_id`, `subnet_id` | Servers on the subnet lose routed and external connectivity, including floating IPs. |
| `network.router.set_gateway` | high | member | `router_id`, `external_network_id` | Subnets behind the router get outbound access to the external network. |
| `network.security_group.create` | low | member | `name`, `description` | Creates a security group (default rules allow only egress). |
| `network.security_group.delete` | high | member | `security_group_id` | Neutron refuses while ports use the group. |
| `network.security_group_rule.create` | high | member | `security_group_id`, `direction`, `ether_type`, `protocol`, `port_range_min`, `port_range_max`, `remote_ip_prefix`, `remote_group_id`, `description` | Traffic matching the rule is allowed on every port using the group, immediately. |
| `network.security_group_rule.delete` | high | member | `security_group_rule_id` | Traffic allowed only by this rule is blocked immediately on every port using the group. |
| `network.subnet.create` | medium | member | `network_id`, `cidr`, `name`, `ip_version`, `gateway_ip`, `disable_gateway`, `is_dhcp_enabled`, `dns_nameservers` | Creates a subnet on a project network. |
| `network.subnet.delete` | high | member | `subnet_id` | Deletes the subnet; Neutron refuses while ports still use its addresses. |

## Behaviour

- **Project boundary.** Neutron returns every project's resources to an admin credential. Listings of ports,
  routers, floating IPs, security groups and rules therefore always send the call's `project_id`. Subnets are
  pinned to the project too, unless a `network_id` is given (to see the subnets of a shared network).
- **Network visibility.** `list_networks` takes `visibility`:
  - `project` (default): the project's own networks;
  - `shared`: networks shared with it;
  - `external`: networks usable for router gateways and floating IPs.

  There is no "all projects" option.
- **Ownership on writes.** Every write checks that the resources it touches belong to the project. Attaching may
  also use a shared or external network. Associating a floating IP with another project's port, or adding another
  project's subnet to a router, gives `scope_denied` before any change.
- **Exposure is HIGH.** Changes that alter who can reach what are high risk:
  - security group rules;
  - floating IP association;
  - router gateways and interface removal.

  An ingress rule open to `0.0.0.0/0` or `::/0` starts its preview with a `WARNING` line.
- **Previews** count ports, subnet interfaces and floating IPs that depend on the target. Counts stop at 50
  (shown as `50+`); port lists for a network or subnet stop at 200.

## Known limitations

- Not live tested. Extension-dependent fields (QoS, DNS, port bindings) appear only when the cloud provides them.
- No trunks, QoS policies, address scopes, subnet pools, BGP, VPN, FWaaS or Octavia resources yet.
- Network and port updates, port security changes and allowed address pairs are not implemented.
