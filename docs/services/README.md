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
| Key Manager (Barbican) | [key_manager.md](key_manager.md) | Unit Tested (metadata only); live unverified |
| Shared File Systems (Manila) | [shared_file_system.md](shared_file_system.md) | Unit Tested; live unverified |
| Bare Metal (Ironic) | [baremetal.md](baremetal.md) | Unit Tested; live unverified |
| Container Infrastructure (Magnum) | [container_infra.md](container_infra.md) | Unit Tested; live unverified |
| Database (Trove) | [database.md](database.md) | Unit Tested; live unverified |
| Instance HA (Masakari) | [instance_ha.md](instance_ha.md) | Unit Tested; live unverified |
| Accelerator (Cyborg) | [accelerator.md](accelerator.md) | Read-only; filter checks only; live unverified |
| Workflow (Mistral) | [workflow.md](workflow.md) | Unit Tested (read-only); live unverified |
| Messaging (Zaqar) | [message.md](message.md) | Unit Tested (read-only); live unverified |
| Services without openstacksdk support | — | Planned (Phase 4, declared REST operations) |

At runtime, `get_service_capabilities` reports the same support levels. `list_resource_types` and `list_operations`
list the exact resources and operations, with their JSON Schemas.

See the [capability matrix](../research/openstack-capability-matrix.md) for what OpenStack and openstacksdk offer, and
[adding a service](../development/adding-a-service.md) for how to add an adapter.
