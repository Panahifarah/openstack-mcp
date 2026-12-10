"""Magnum (container infrastructure) adapter: clusters and cluster templates.

Cluster templates' proxy settings (``http_proxy``, ``https_proxy``) can embed credentials, and
``discovery_url`` is a bootstrap secret, so none of them is returned. Kubeconfigs and cluster
certificates are not offered. Magnum lists only the token's project.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from pydantic import Field

from openstack_mcp.core.errors import ErrorCategory, ToolError
from openstack_mcp.security.policy import Risk
from openstack_mcp.services.base import (
    REGISTRY,
    ActionResult,
    Args,
    OperationDescriptor,
    ResourceDescriptor,
    SdkModel,
    Uuid,
    owned_target,
)

if TYPE_CHECKING:
    from openstack.container_infrastructure_management.v1._proxy import Proxy as MagnumProxy

    from openstack_mcp.core.execution import ExecutionContext

SERVICE = "container-infrastructure-management"
KIND = "container-infrastructure-management"


def _magnum(ctx: ExecutionContext) -> MagnumProxy:
    return ctx.conn.container_infrastructure_management


class Cluster(SdkModel):
    id: str
    name: str | None = None
    status: str | None = None
    status_reason: str | None = None
    cluster_template_id: str | None = None
    coe_version: str | None = None
    master_count: int | None = None
    node_count: int | None = None
    api_address: str | None = None
    master_addresses: list[str] | None = None
    node_addresses: list[str] | None = None
    keypair: str | None = None
    flavor_id: str | None = None
    master_flavor_id: str | None = None
    stack_id: str | None = None
    project_id: str | None = None
    created_at: str | None = None
    updated_at: str | None = None


class ClusterTemplate(SdkModel):
    id: str
    name: str | None = None
    coe: str | None = None
    image_id: str | None = None
    flavor_id: str | None = None
    master_flavor_id: str | None = None
    external_network_id: str | None = None
    network_driver: str | None = None
    volume_driver: str | None = None
    is_public: bool | None = None
    is_tls_disabled: bool | None = None
    is_master_lb_enabled: bool | None = None
    is_floating_ip_enabled: bool | None = None
    labels: dict[str, Any] | None = None


REGISTRY.resource(
    ResourceDescriptor(
        SERVICE,
        "cluster",
        "Container clusters (for example Kubernetes) of the project.",
        Cluster,
        list_fn=lambda ctx, q, p: _magnum(ctx).clusters(**q),
        get_fn=lambda ctx, i, p: _magnum(ctx).get_cluster(i),
        marker_supported=True,
        owner_attr="project_id",
    )
)
REGISTRY.resource(
    ResourceDescriptor(
        SERVICE,
        "cluster_template",
        "Cluster templates available to the project. Proxy settings are not returned.",
        ClusterTemplate,
        list_fn=lambda ctx, q, p: _magnum(ctx).cluster_templates(**q),
        get_fn=lambda ctx, i, p: _magnum(ctx).get_cluster_template(i),
        marker_supported=True,
    )
)


class CreateClusterArgs(Args):
    name: str = Field(max_length=242, pattern=r"^[A-Za-z][A-Za-z0-9_.-]*$")
    cluster_template_id: Uuid
    master_count: int = Field(default=1, ge=1, le=9)
    node_count: int = Field(default=1, ge=0, le=500)
    keypair: str | None = Field(default=None, max_length=255)
    flavor_id: str | None = Field(default=None, max_length=255)
    master_flavor_id: str | None = Field(default=None, max_length=255)
    create_timeout: int | None = Field(default=None, ge=1, le=1440, description="Minutes.")


def _create_cluster(ctx: ExecutionContext, p: CreateClusterArgs) -> ActionResult:
    cluster = _magnum(ctx).create_cluster(**p.model_dump(exclude_none=True))
    ctx.targets.append(cluster.id)
    ctx.accepted()
    return ActionResult(
        operation=f"{KIND}.cluster.create",
        resource_type=f"{KIND}.cluster",
        resource_id=cluster.id,
        resource_name=p.name,
        state=cluster.status or "CREATE_IN_PROGRESS",
        final=False,
    )


class ClusterRef(Args):
    cluster_id: Uuid


class ResizeClusterArgs(ClusterRef):
    node_count: int = Field(ge=0, le=500, description="New number of worker nodes.")


def _cluster_deps(ctx: ExecutionContext, p: Any) -> list[str]:
    cluster = _magnum(ctx).get_cluster(p.cluster_id)
    deps = [
        f"status: {cluster.status}",
        f"{cluster.master_count} master(s), {cluster.node_count} worker node(s)",
    ]
    new = getattr(p, "node_count", None)
    if new is not None and cluster.node_count is not None and new < cluster.node_count:
        deps.insert(
            0,
            f"WARNING: removes {cluster.node_count - new} worker node(s); their pods are "
            "evicted and local data is lost",
        )
    return deps


def _resize(ctx: ExecutionContext, p: ResizeClusterArgs) -> ActionResult:
    cluster = _magnum(ctx).get_cluster(p.cluster_id)
    if cluster.node_count == p.node_count:
        raise ToolError(
            ErrorCategory.INVALID_ARGUMENT,
            f"The cluster already has {p.node_count} worker node(s).",
        )
    previous = cluster.node_count  # update_cluster changes the object in place
    _magnum(ctx).update_cluster(cluster, node_count=p.node_count)
    ctx.accepted()
    return ActionResult(
        operation=f"{KIND}.cluster.resize",
        resource_type=f"{KIND}.cluster",
        resource_id=cluster.id,
        resource_name=cluster.name,
        state="UPDATE_IN_PROGRESS",
        final=False,
        detail={"node_count": p.node_count, "previous_node_count": previous},
    )


def _delete_cluster(ctx: ExecutionContext, p: ClusterRef) -> ActionResult:
    _magnum(ctx).delete_cluster(p.cluster_id, ignore_missing=False)
    ctx.accepted()
    return ActionResult(
        operation=f"{KIND}.cluster.delete",
        resource_type=f"{KIND}.cluster",
        resource_id=p.cluster_id,
        state="DELETE_IN_PROGRESS",
        final=False,
    )


_cluster_target = owned_target(
    f"{KIND}.cluster", lambda c, i: _magnum(c).get_cluster(i), "cluster_id"
)

for _op in (
    OperationDescriptor(
        SERVICE,
        "cluster",
        "create",
        "Create cluster",
        "Creates a cluster from a template. Magnum builds it with a Heat stack.",
        Risk.MEDIUM,
        CreateClusterArgs,
        _create_cluster,
        consequences=("Creates servers, volumes, networks and load balancers that consume quota.",),
    ),
    OperationDescriptor(
        SERVICE,
        "cluster",
        "resize",
        "Resize cluster",
        "Changes the number of worker nodes.",
        Risk.HIGH,
        ResizeClusterArgs,
        _resize,
        target=_cluster_target,
        dependencies=_cluster_deps,
        consequences=("Shrinking deletes worker nodes chosen by Magnum.",),
    ),
    OperationDescriptor(
        SERVICE,
        "cluster",
        "delete",
        "Delete cluster",
        "Deletes a cluster and everything Magnum created for it.",
        Risk.HIGH,
        ClusterRef,
        _delete_cluster,
        target=_cluster_target,
        dependencies=_cluster_deps,
        consequences=(
            "Every node, volume and load balancer of the cluster is deleted, with the workloads "
            "and their data.",
        ),
    ),
):
    REGISTRY.operation(_op)
