"""Static knowledge about OpenStack services.

This describes OpenStack and openstacksdk 4.26, not this server. What this server
implements for a service is derived at runtime from the registered resource and operation
descriptors (see ``openstack_mcp.services.registry``), never from this table.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum


class SdkSupport(StrEnum):
    PROXY = "proxy"  # typed SDK proxy with resource classes
    ADAPTER = "adapter"  # keystoneauth Adapter only: raw REST through declared operations
    NONE = "none"


class VersionMechanism(StrEnum):
    MICROVERSION = "microversion"  # OpenStack-API-Version header negotiation
    MINOR_VERSION = "minor_version"  # documentary minor version in the version document
    EXTENSIONS = "extensions"  # Neutron: GET /v2.0/extensions
    INFO = "info"  # Swift: GET /info
    NONE = "none"


@dataclass(frozen=True, slots=True)
class ServiceInfo:
    service_type: str
    project: str
    sdk_attr: str | None
    sdk: SdkSupport
    versioning: VersionMechanism
    core: bool = False


SERVICES: tuple[ServiceInfo, ...] = (
    ServiceInfo(
        "identity", "keystone", "identity", SdkSupport.PROXY, VersionMechanism.MINOR_VERSION, True
    ),
    ServiceInfo(
        "compute", "nova", "compute", SdkSupport.PROXY, VersionMechanism.MICROVERSION, True
    ),
    ServiceInfo(
        "network", "neutron", "network", SdkSupport.PROXY, VersionMechanism.EXTENSIONS, True
    ),
    ServiceInfo("image", "glance", "image", SdkSupport.PROXY, VersionMechanism.MINOR_VERSION, True),
    ServiceInfo(
        "block-storage",
        "cinder",
        "block_storage",
        SdkSupport.PROXY,
        VersionMechanism.MICROVERSION,
        True,
    ),
    ServiceInfo(
        "placement", "placement", "placement", SdkSupport.PROXY, VersionMechanism.MICROVERSION, True
    ),
    ServiceInfo("object-store", "swift", "object_store", SdkSupport.PROXY, VersionMechanism.INFO),
    ServiceInfo(
        "shared-file-system",
        "manila",
        "shared_file_system",
        SdkSupport.PROXY,
        VersionMechanism.MICROVERSION,
    ),
    ServiceInfo(
        "load-balancer",
        "octavia",
        "load_balancer",
        SdkSupport.PROXY,
        VersionMechanism.MINOR_VERSION,
    ),
    ServiceInfo("dns", "designate", "dns", SdkSupport.PROXY, VersionMechanism.MINOR_VERSION),
    ServiceInfo("orchestration", "heat", "orchestration", SdkSupport.PROXY, VersionMechanism.NONE),
    ServiceInfo(
        "key-manager", "barbican", "key_manager", SdkSupport.PROXY, VersionMechanism.MICROVERSION
    ),
    ServiceInfo(
        "baremetal", "ironic", "baremetal", SdkSupport.PROXY, VersionMechanism.MICROVERSION
    ),
    ServiceInfo(
        "baremetal-introspection",
        "ironic-inspector",
        "baremetal_introspection",
        SdkSupport.PROXY,
        VersionMechanism.NONE,
    ),
    ServiceInfo(
        "accelerator", "cyborg", "accelerator", SdkSupport.PROXY, VersionMechanism.MICROVERSION
    ),
    ServiceInfo(
        "container-infrastructure-management",
        "magnum",
        "container_infrastructure_management",
        SdkSupport.PROXY,
        VersionMechanism.MICROVERSION,
    ),
    ServiceInfo("database", "trove", "database", SdkSupport.PROXY, VersionMechanism.NONE),
    ServiceInfo("workflow", "mistral", "workflow", SdkSupport.PROXY, VersionMechanism.NONE),
    ServiceInfo("message", "zaqar", "message", SdkSupport.PROXY, VersionMechanism.NONE),
    ServiceInfo(
        "instance-ha", "masakari", "instance_ha", SdkSupport.PROXY, VersionMechanism.MICROVERSION
    ),
    ServiceInfo("alarm", "aodh", "alarm", SdkSupport.ADAPTER, VersionMechanism.NONE),
    ServiceInfo("meter", "ceilometer", "meter", SdkSupport.ADAPTER, VersionMechanism.NONE),
    ServiceInfo(
        "resource-optimization",
        "watcher",
        "resource_optimization",
        SdkSupport.ADAPTER,
        VersionMechanism.MICROVERSION,
    ),
    ServiceInfo("rating", "cloudkitty", "rating", SdkSupport.ADAPTER, VersionMechanism.NONE),
    ServiceInfo(
        "application-container",
        "zun",
        "application_container",
        SdkSupport.ADAPTER,
        VersionMechanism.MICROVERSION,
    ),
    ServiceInfo(
        "nfv-orchestration",
        "tacker",
        "nfv_orchestration",
        SdkSupport.ADAPTER,
        VersionMechanism.NONE,
    ),
    ServiceInfo("reservation", "blazar", "reservation", SdkSupport.ADAPTER, VersionMechanism.NONE),
    ServiceInfo("backup", "freezer", "backup", SdkSupport.ADAPTER, VersionMechanism.NONE),
    ServiceInfo(
        "admin-logic", "adjutant", "admin_logic", SdkSupport.ADAPTER, VersionMechanism.NONE
    ),
    ServiceInfo(
        "root-cause-analysis",
        "vitrage",
        "root_cause_analysis",
        SdkSupport.ADAPTER,
        VersionMechanism.NONE,
    ),
    ServiceInfo("metric-storage", "aetos", None, SdkSupport.NONE, VersionMechanism.NONE),
)

BY_TYPE: dict[str, ServiceInfo] = {s.service_type: s for s in SERVICES}

# Catalog aliases seen in real deployments, mapped to the official service type.
ALIASES: dict[str, str] = {
    "volumev3": "block-storage",
    "volumev2": "block-storage",
    "volume": "block-storage",
    "block-store": "block-storage",
    "object-storage": "object-store",
    "sharev2": "shared-file-system",
    "share": "shared-file-system",
    "load-balancing": "load-balancer",
    "baremetal-inspector": "baremetal-introspection",
    "container-infra": "container-infrastructure-management",
    "messaging": "message",
    "infra-optim": "resource-optimization",
    "metering": "meter",
    "alarming": "alarm",
    "nfv-orchestration": "nfv-orchestration",
    "ha": "instance-ha",
}


def official_type(catalog_type: str) -> str:
    return ALIASES.get(catalog_type, catalog_type)
