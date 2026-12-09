"""Dedicated read tools for Octavia, Designate, Heat, Swift, Barbican, Manila, Ironic, Magnum,
Trove, Masakari and Mistral; Cyborg and Zaqar are reachable through the generic tools only.

Their writes are reachable through ``execute_service_operation`` only, which keeps the tool
listing small; ``list_operations`` describes them.
"""

from __future__ import annotations

from openstack_mcp.services import accelerator as _cyborg  # noqa: F401  # registers descriptors
from openstack_mcp.services import alarm as _aodh  # noqa: F401
from openstack_mcp.services import application_container as _zun  # noqa: F401
from openstack_mcp.services import baremetal as _ironic  # noqa: F401
from openstack_mcp.services import container_infra as _magnum  # noqa: F401
from openstack_mcp.services import database as _trove  # noqa: F401
from openstack_mcp.services import dns as _dns  # noqa: F401
from openstack_mcp.services import instance_ha as _masakari  # noqa: F401
from openstack_mcp.services import key_manager as _barbican  # noqa: F401
from openstack_mcp.services import load_balancer as _octavia  # noqa: F401
from openstack_mcp.services import message as _zaqar  # noqa: F401
from openstack_mcp.services import object_store as _swift  # noqa: F401
from openstack_mcp.services import orchestration as _heat  # noqa: F401
from openstack_mcp.services import rating as _cloudkitty  # noqa: F401
from openstack_mcp.services import reservation as _blazar  # noqa: F401
from openstack_mcp.services import resource_optimization as _watcher  # noqa: F401
from openstack_mcp.services import shared_file_system as _manila  # noqa: F401
from openstack_mcp.services import workflow as _mistral  # noqa: F401
from openstack_mcp.services.base import REGISTRY
from openstack_mcp.tools.factory import get_tool, list_tool
from openstack_mcp.tools.spec import ToolSpec

# (resource key, tool name, title, description, toolset, id field for get tools)
READS: list[tuple[str, str, str, str, str, str | None]] = [
    (
        "load-balancer.load_balancer",
        "list_load_balancers",
        "List load balancers",
        "List the project's load balancers with VIP and status.",
        "load_balancer",
        None,
    ),
    (
        "load-balancer.load_balancer",
        "get_load_balancer",
        "Get load balancer",
        "Show one load balancer with its listener and pool IDs.",
        "load_balancer",
        "load_balancer_id",
    ),
    ("dns.zone", "list_dns_zones", "List DNS zones", "List the project's DNS zones.", "dns", None),
    (
        "dns.recordset",
        "list_dns_recordsets",
        "List DNS record sets",
        "List the record sets of one zone. Filter by name, type or record data.",
        "dns",
        None,
    ),
    (
        "orchestration.stack",
        "list_stacks",
        "List stacks",
        "List the project's Heat stacks with status.",
        "orchestration",
        None,
    ),
    (
        "orchestration.stack",
        "get_stack",
        "Get stack",
        "Show one stack's status and reason. Parameters and outputs are never returned.",
        "orchestration",
        "stack_id",
    ),
    (
        "orchestration.stack_event",
        "list_stack_events",
        "List stack events",
        "List a stack's events: which resource changed or failed, and why.",
        "orchestration",
        None,
    ),
    (
        "object-store.container",
        "list_containers",
        "List containers",
        "List the project's object storage containers with object counts and size.",
        "object_store",
        None,
    ),
    (
        "object-store.object",
        "list_objects",
        "List objects",
        'List object names and sizes in a container (never content). Use delimiter "/" for '
        "one folder level.",
        "object_store",
        None,
    ),
    (
        "key-manager.secret",
        "list_secrets",
        "List secrets",
        "List the project's Barbican secrets: names, types, expiry. Payloads are never returned.",
        "key_manager",
        None,
    ),
    (
        "shared-file-system.share",
        "list_shares",
        "List shares",
        "List the project's Manila shares with protocol, size and status.",
        "shared_file_system",
        None,
    ),
    (
        "shared-file-system.export_location",
        "list_share_export_locations",
        "List share export locations",
        "List the mount paths of one share.",
        "shared_file_system",
        None,
    ),
    (
        "baremetal.node",
        "list_baremetal_nodes",
        "List bare metal nodes",
        "List Ironic nodes with power, provision and maintenance state. No credentials.",
        "baremetal",
        None,
    ),
    (
        "baremetal.node",
        "get_baremetal_node",
        "Get bare metal node",
        "Show one Ironic node's state, last error and instance. No credentials.",
        "baremetal",
        "node_id",
    ),
    (
        "container-infrastructure-management.cluster",
        "list_coe_clusters",
        "List container clusters",
        "List the project's Magnum clusters with status and node counts.",
        "container_infra",
        None,
    ),
    (
        "database.instance",
        "list_database_instances",
        "List database instances",
        "List the project's Trove database instances with datastore and status.",
        "database",
        None,
    ),
    (
        "workflow.execution",
        "list_workflow_executions",
        "List workflow executions",
        "List Mistral workflow executions with status and errors (no inputs or outputs).",
        "workflow",
        None,
    ),
    (
        "instance-ha.notification",
        "list_ha_notifications",
        "List HA notifications",
        "List Masakari failure notifications and their recovery status.",
        "instance_ha",
        None,
    ),
]


def extended_tools() -> list[ToolSpec]:
    res = REGISTRY.resources
    specs: list[ToolSpec] = []
    for key, name, title, description, toolset, id_field in READS:
        if id_field:
            specs.append(get_tool(res[key], name, title, description, toolset, id_field))
        else:
            specs.append(list_tool(res[key], name, title, description, toolset))
    return specs
