# Services

There is one page per implemented service adapter. Each page lists:
- resources and operations, generated from the registry;
- risk levels and typical roles;
- pagination;
- behaviour and known limitations.

| Service | Page | Status |
|---|---|---|
| Identity (Keystone) | [identity.md](identity.md) | Unit Tested; live unverified |
| Compute (Nova) | [compute.md](compute.md) | Unit Tested; live unverified |
| Network (Neutron) | [network.md](network.md) | Unit Tested; live unverified |
| Image (Glance) | [image.md](image.md) | Unit Tested; live unverified |
| Block Storage (Cinder) | [block_storage.md](block_storage.md) | Unit Tested; live unverified |
| Placement | [placement.md](placement.md) | Unit Tested (read-only); live unverified |
| Load Balancer (Octavia) | [load_balancer.md](load_balancer.md) | Unit Tested; live unverified |
| DNS (Designate) | [dns.md](dns.md) | Unit Tested; live unverified |
| Orchestration (Heat) | [orchestration.md](orchestration.md) | Unit Tested; live unverified |
| Object Storage (Swift) | [object_store.md](object_store.md) | Unit Tested (metadata only); live unverified |
| Other services | — | Planned (Phase 4) |

At runtime, `get_service_capabilities` reports the same support levels. `list_resource_types` and `list_operations`
list the exact resources and operations, with their JSON Schemas.

See the [capability matrix](../research/openstack-capability-matrix.md) for what OpenStack and openstacksdk offer, and
[adding a service](../development/adding-a-service.md) for how to add an adapter.
