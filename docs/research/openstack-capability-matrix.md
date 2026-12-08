# OpenStack capability matrix

Research date: 2026-12-08. Sources:

- [releases.openstack.org](https://releases.openstack.org/): 2026.2 Hibiscus, released 2026-09-30, is the newest maintained series. 2026.1 Gazpacho is maintained, and 2027.1 Indri is in development.
- The service-types registry ([service-types.json](https://service-types.openstack.org/service-types.json), 2026-11-24).
- Governance `projects.yaml` and `legacy.yaml` (master `f400c8f2`).
- openstacksdk 4.26.0, introspected locally.
- Each service's source at `stable/2026.1` and `stable/2026.2`.

**This document describes OpenStack and the SDK. It does not describe this server.** What this server implements is
tracked in [implementation-status.md](../implementation-status.md), where a status changes only with test evidence.
The column "This server" below is a pointer to that status.

## Legend

- **SDK**:
  - **Proxy (n)**: openstacksdk has a typed proxy with *n* resource modules.
  - **Adapter**: no typed resources. The SDK returns a keystoneauth `Adapter` bound to the service type, which supports catalog-resolved raw REST calls.
  - **None**: no SDK attribute.
- **SDK max µv**: the highest microversion the SDK's typed resources request. The SDK negotiates `min(resource max, server max)`.
- **Default policy**: the role the upstream default policy (secure RBAC) needs for typical reads and writes. Each deployment can override it. Always verify against the target cloud.

## Core services

| Service | Type | 2026.1 / 2026.2 API | Version mechanism | SDK | SDK max µv | Pagination | Default policy (typical) | This server |
|---|---|---|---|---|---|---|---|---|
| Keystone | `identity` | v3.14 / v3.14 | minor version in version document | Proxy (30) | — | marker/limit on some lists; most lists unpaged | reads: reader (project) / admin or system reader for users, domains, endpoints; writes: admin | see status |
| Nova | `compute` | 2.103 / **2.104** | `OpenStack-API-Version: compute X.Y` | Proxy (25) | **2.100** | marker/limit; `changes-since` | reads: project reader; lifecycle: project member; hypervisors, services, aggregates, migrations: admin | see status |
| Neutron | `network` | v2.0 | **extensions** (`GET /v2.0/extensions`), no microversions | Proxy (68) | — | marker/limit, sort_key/sort_dir (if `pagination`/`sorting` extensions) | reads: project reader; writes: project member; agents, segments, provider attrs, RBAC: admin | see status |
| Glance | `image` | 2.17 / 2.18* | minor version in version document | Proxy (13) | — | marker/limit | reads: reader; create/update: member; publicize, locations: admin | see status |
| Cinder | `block-storage` | 3.71 / 3.71 | `OpenStack-API-Version: volume 3.X` | Proxy v3 (27) | **3.65** | marker/limit/offset | reads: reader; writes: member; manage/unmanage, migrate, types: admin | see status |
| Placement | `placement` | 1.39 / 1.39 | `OpenStack-API-Version: placement 1.X` | Proxy (9) | 1.38 | **none** for most lists (filter instead) | admin by default (`placement` role or admin) | see status |

\* Glance reports 2.18 only when `image_cache_dir` is configured, otherwise 2.17.

## Additional services (active official projects)

| Service | Project | Type | 2026.2 API | SDK | Notes | This server |
|---|---|---|---|---|---|---|
| Object storage | Swift | `object-store` | v1 | Proxy (4) | capabilities via `GET /info`; account/container/object; large objects | see status |
| Shared file systems | Manila | `shared-file-system` | 2.99 (2026.1: 2.95) | Proxy (21) | SDK max µv **2.82** | see status |
| Load balancer | Octavia | `load-balancer` | v2.30 | Proxy (14) | no version discovery document (SDK hard-codes this) | see status |
| DNS | Designate | `dns` | v2.4 | Proxy (14) | zones, recordsets, PTR, transfers | see status |
| Orchestration | Heat | `orchestration` | v1 | Proxy (10) | no microversions | see status |
| Key manager | Barbican | `key-manager` | 1.2 (2026.1: 1.1) | Proxy (9) | **secret payloads must never be returned** | see status |
| Bare metal | Ironic | `baremetal` | 1.115 (2026.1: 1.111) | Proxy (13) | SDK max µv 1.115; system scope typical | see status |
| Bare metal introspection | ironic-inspector | `baremetal-introspection` | v1 | Proxy (2) | no 2026.1/2026.2 release found; Ironic has built-in inspection [inferred] | see status |
| Accelerators | Cyborg | `accelerator` | v2 | Proxy (5) | | see status |
| Container infrastructure | Magnum | `container-infrastructure-management` | v1 | Proxy (4) | small SDK coverage | see status |
| Database | Trove | `database` | v1 | Proxy (4) | small SDK coverage | see status |
| Workflow | Mistral | `workflow` | v2 | Proxy (3) | small SDK coverage | see status |
| Messaging | Zaqar | `message` | v2 | Proxy (4) | | see status |
| Instance HA | Masakari | `instance-ha` | v1 | Proxy (4) | | see status |
| Alarming | Aodh | `alarm` | v2 | **Adapter** | raw REST only | see status |
| Metering | Ceilometer | `meter` | — | **Adapter** | Ceilometer no longer serves a public REST API in recent releases [inferred; verify before implementing] | see status |
| Metric storage | Aetos | `metric-storage` | — | **None** | new Telemetry deliverable (Prometheus-compatible) | see status |
| Resource optimization | Watcher | `resource-optimization` | v1 (microversioned) | **Adapter** | raw REST only | see status |
| Rating | CloudKitty | `rating` | v1/v2 | **Adapter** | raw REST only | see status |
| Application container | Zun | `application-container` | v1 (microversioned) | **Adapter** | raw REST only | see status |
| NFV orchestration | Tacker | `nfv-orchestration` | v1/v2 | **Adapter** | raw REST only | see status |
| Reservation | Blazar | `reservation` | v1 | **Adapter** | raw REST only | see status |
| Backup | Freezer | `backup` | v2 | **Adapter** | Freezer is active (19.0.0 in 2026.2), not retired | see status |
| Admin logic | Adjutant | `admin-logic` | v1 | **Adapter** | | see status |
| Root cause analysis | Vitrage | `root-cause-analysis` | v1 | **Adapter** | no server release in 2026.2 found [inferred] | see status |

## Retired services (not implemented; listed so the omission is deliberate)

From governance `legacy.yaml`:

| Project | Type | Retired on |
|---|---|---|
| Senlin | `clustering` | 2024-05-10 (the SDK proxy still exists, with removal warnings) |
| Murano, Sahara, Solum, ec2-api | `application-catalog`, `data-processing`, `application-deployment`, `ec2-api` | 2024-05-10 |
| Monasca | `monitoring*` | 2025-08-11 |
| Venus | `log-management` | 2026-06-02 |
| Panko | `event` | 2022-07-15 |
| Karbor, Qinling, Searchlight, Congress, Tricircle | various | 2020 |
| Gnocchi | (metric) | left OpenStack 2017-03-20 |

The brief asks for a Senlin adapter. Senlin is retired, so it is **not planned**. The SDK proxy exists but upstream is
gone. If a deployment still runs Senlin, the controlled REST extension mechanism can declare operations for it as a
vendor extension.

## Version-handling consequences

1. **The SDK lags the newest microversions.** Nova 2.101–2.104, Cinder 3.66–3.71 and Manila 2.83–2.99 are unreachable through typed SDK resources. Operations that need them must go through declared raw-REST operations with an explicit `microversion`.
2. **Discovery must be per endpoint.** Read `min_version` and `max_version` from `adapter.get_endpoint_data()` at runtime, and never hard-code the numbers in this table.
3. **Neutron capabilities are extensions.** Check `GET /v2.0/extensions` before offering trunks, QoS, segments, port forwarding, RBAC and similar features.
4. **Octavia has no discovery document.** Treat the version as reported by its root endpoint.
5. **Placement and many Keystone lists are not paginated.** Bound them by filters and `islice`, and say so in the tool description.

## Permissions model

All authorization is enforced by OpenStack (oslo.policy). This server never assumes a role grants access. It reports
policy denials (HTTP 403) as `forbidden` and quota denials as `quota_exceeded`, which are different categories. Tools
document their *typical* required role from the upstream default policy. Deployments can and do change these.
