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
| Accelerator (Cyborg) | [accelerator.md](accelerator.md) | Implemented (read-only); no own tests; live unverified |
| Workflow (Mistral) | [workflow.md](workflow.md) | Unit Tested (read-only); live unverified |
| Messaging (Zaqar) | [message.md](message.md) | Unit Tested (read-only); live unverified |
| Alarm (Aodh) | [alarm.md](alarm.md) | Unit Tested; declared REST; live unverified |
| Resource optimization (Watcher) | [resource_optimization.md](resource_optimization.md) | Unit Tested; declared REST; live unverified |
| Rating (CloudKitty) | [rating.md](rating.md) | Unit Tested (read-only); declared REST; live unverified |
| Application container (Zun) | [application_container.md](application_container.md) | Unit Tested; declared REST; live unverified |
| Reservation (Blazar) | [reservation.md](reservation.md) | Unit Tested; declared REST; live unverified |
| Tacker, Freezer, Adjutant | — | Deferred, see below |

At runtime, `get_service_capabilities` reports the same support levels. `list_resource_types` and `list_operations`
list the exact resources and operations, with their JSON Schemas.

## Declared REST calls

openstacksdk has no typed resources for Aodh, Watcher, CloudKitty, Zun and Blazar. Their adapters use declared REST
calls (`src/openstack_mcp/services/rest.py`, ADR-004):

- Each call is declared in code with the service type, HTTP method, a fixed path template, the major API version,
  the microversion header and the key that wraps the response items. Declarations are checked at import.
- The model never supplies a URL or a path. Values for the template's placeholders must be one plain path segment
  (letters, digits, `.`, `_`, `:`, `~`, `-`; no `/` or dot-segments) and are percent-encoded.
- Requests go through the service's openstacksdk proxy, which takes the endpoint from the catalog for the scope's
  region and interface, adds the token, and raises on HTTP errors.
- Paths are relative to the root of the declared major version, found by version discovery whether the catalog
  entry is versioned or not. A cloud that does not offer that major version gets an `unsupported` error, never a
  call to another version. If the service publishes no version document, the catalog URL is used as-is; the call can
  then fail with `not_found`.
- Lists from these services are not checked by openstacksdk's query validation; their filters are checked on the
  wire in `tests/unit/test_declared_services.py`.

## Deferred services

- **Tacker** (NFV orchestration): its version discovery points to the legacy `/v1.0` API while the ETSI SOL APIs live
  elsewhere; it also needs ETSI `Version` headers and `Link`-header paging, and VNF instances carry VIM credentials.
- **Freezer** (backup): paging is offset-based although documented as markers, search is a JSON body on GET, and most
  fields (backup metadata, job actions) can carry credentials.
- **Adjutant** (admin logic): its read endpoints mostly return tokens and personal data (e-mail addresses, task
  data).

See the [capability matrix](../research/openstack-capability-matrix.md) for what OpenStack and openstacksdk offer, and
[adding a service](../development/adding-a-service.md) for how to add an adapter.
