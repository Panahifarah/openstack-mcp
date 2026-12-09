"""Glance (image) adapter.

Glance returns other projects' private images to an admin credential. Listings therefore keep
only images the project can use: its own, public, community, and shared ones. ``locations`` and
``direct_url`` are never returned; they can expose backend storage URLs.

Importing from a URL makes Glance fetch that URL from inside the cloud. It is only offered when
the cloud profile sets ``policy.allow_url_import``.
"""

from __future__ import annotations

from collections.abc import Iterable, Iterator
from typing import TYPE_CHECKING, Any, Literal
from urllib.parse import urlsplit

from pydantic import Field, field_validator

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
    count_upto,
    done,
    owned_target,
)

if TYPE_CHECKING:
    from openstack_mcp.core.execution import ExecutionContext

SERVICE = "image"
Visibility = Literal["public", "private", "shared", "community"]


class Image(SdkModel):
    id: str
    name: str | None = None
    status: str | None = None
    visibility: str | None = None
    owner: str | None = Field(default=None, description="Owning project ID.")
    disk_format: str | None = None
    container_format: str | None = None
    size: int | None = Field(default=None, description="Bytes.")
    virtual_size: int | None = None
    min_disk: int | None = Field(default=None, description="GiB.")
    min_ram: int | None = Field(default=None, description="MiB.")
    is_protected: bool | None = None
    is_hidden: bool | None = None
    os_distro: str | None = None
    os_version: str | None = None
    architecture: str | None = None
    hash_algo: str | None = None
    hash_value: str | None = None
    tags: list[str] | None = None
    created_at: str | None = None
    updated_at: str | None = None


class ImageFilters(Args):
    name: str | None = Field(default=None, max_length=255)
    visibility: Visibility | None = None
    status: (
        Literal[
            "queued",
            "saving",
            "uploading",
            "importing",
            "active",
            "deactivated",
            "killed",
            "deleted",
            "pending_delete",
        ]
        | None
    ) = None
    tag: str | None = Field(default=None, max_length=255)
    sort_key: Literal["name", "created_at", "updated_at", "size", "status"] | None = None
    sort_dir: Literal["asc", "desc"] | None = None


def usable(ctx: ExecutionContext, images: Iterable[Any]) -> Iterator[Any]:
    for image in images:
        if image.visibility != "private" or ctx.project_id is None or image.owner == ctx.project_id:
            yield image


def _images(ctx: ExecutionContext, q: dict[str, Any], parent: str | None) -> Any:
    query = dict(q)
    if query.get("visibility") == "private" and ctx.project_id:
        query["owner"] = ctx.project_id
    return usable(ctx, ctx.glance.images(**query))


def _get_image(ctx: ExecutionContext, image_id: str, parent: str | None) -> Any:
    image = ctx.glance.get_image(image_id)
    if not any(True for _ in usable(ctx, [image])):
        raise ToolError(ErrorCategory.SCOPE_DENIED, "The image is private to a different project.")
    return image


REGISTRY.resource(
    ResourceDescriptor(
        SERVICE,
        "image",
        "Images the project can use: its own, public, community and shared.",
        Image,
        list_fn=_images,
        get_fn=_get_image,
        filters=ImageFilters,
        marker_supported=True,
    )
)


class ImageRef(Args):
    image_id: Uuid


_target = owned_target("image", lambda c, i: c.glance.get_image(i), "image_id", "owner")


def _image_deps(ctx: ExecutionContext, p: Any) -> list[str]:
    image = ctx.glance.get_image(p.image_id)
    deps = [f"visibility {image.visibility}, status {image.status}"]
    if image.is_protected:
        deps.append("the image is protected: deletion fails until protection is removed")
    servers = count_upto(ctx.conn.compute.servers(image=p.image_id))
    if servers != "0":
        deps.append(f"{servers} server(s) of this project were booted from it")
    return deps


class UpdateImageArgs(ImageRef):
    name: str | None = Field(default=None, min_length=1, max_length=255)
    min_disk: int | None = Field(default=None, ge=0)
    min_ram: int | None = Field(default=None, ge=0)
    os_distro: str | None = Field(default=None, max_length=64)
    os_version: str | None = Field(default=None, max_length=64)
    tags: list[str] | None = Field(default=None, max_length=32)


def _update(ctx: ExecutionContext, p: UpdateImageArgs) -> ActionResult:
    attrs = p.model_dump(exclude_none=True, exclude={"image_id"})
    if not attrs:
        raise ToolError(ErrorCategory.INVALID_ARGUMENT, "Nothing to update.")
    image = ctx.glance.update_image(p.image_id, **attrs)
    return done("image.image.update", "image.image", image)


class VisibilityArgs(ImageRef):
    visibility: Visibility


def _set_visibility(ctx: ExecutionContext, p: VisibilityArgs) -> ActionResult:
    image = ctx.glance.update_image(p.image_id, visibility=p.visibility)
    return done("image.image.set_visibility", "image.image", image, visibility=image.visibility)


class ProtectArgs(ImageRef):
    protected: bool


def _protect(ctx: ExecutionContext, p: ProtectArgs) -> ActionResult:
    image = ctx.glance.update_image(p.image_id, is_protected=p.protected)
    return done("image.image.set_protected", "image.image", image, protected=image.is_protected)


def _deactivate(ctx: ExecutionContext, p: ImageRef) -> ActionResult:
    ctx.glance.deactivate_image(p.image_id)
    return done("image.image.deactivate", "image.image", ctx.glance.get_image(p.image_id))


def _reactivate(ctx: ExecutionContext, p: ImageRef) -> ActionResult:
    ctx.glance.reactivate_image(p.image_id)
    return done("image.image.reactivate", "image.image", ctx.glance.get_image(p.image_id))


def _delete(ctx: ExecutionContext, p: ImageRef) -> ActionResult:
    ctx.glance.delete_image(p.image_id, ignore_missing=False)
    return done("image.image.delete", "image.image", rid=p.image_id)


class ImportArgs(Args):
    name: str = Field(min_length=1, max_length=255)
    url: str = Field(max_length=2048, description="https URL Glance downloads the image from.")
    disk_format: Literal[
        "qcow2", "raw", "vmdk", "vdi", "iso", "vhd", "vhdx", "ami", "aki", "ari", "ploop"
    ] = "qcow2"
    container_format: Literal["bare", "ovf", "ova", "aki", "ari", "ami", "docker"] = "bare"
    min_disk: int | None = Field(default=None, ge=0)
    min_ram: int | None = Field(default=None, ge=0)

    @field_validator("url")
    @classmethod
    def _https(cls, value: str) -> str:
        parts = urlsplit(value)
        if parts.scheme != "https" or not parts.hostname:
            raise ValueError("only https URLs with a host name are accepted")
        if parts.username or parts.password:
            raise ValueError("URLs with credentials are not accepted")
        return value


def _import(ctx: ExecutionContext, p: ImportArgs) -> ActionResult:
    if not ctx.profile.policy.allow_url_import:
        raise ToolError(
            ErrorCategory.POLICY_DENIED,
            "URL import is disabled for this cloud (policy.allow_url_import).",
        )
    meta: dict[str, Any] = {}
    if p.min_disk is not None:
        meta["min_disk"] = p.min_disk
    if p.min_ram is not None:
        meta["min_ram"] = p.min_ram
    image = ctx.glance.create_image(
        p.name,
        disk_format=p.disk_format,
        container_format=p.container_format,
        use_import=True,
        import_method="web-download",
        uri=p.url,
        meta=meta or None,
        wait=False,
        allow_duplicates=True,
    )
    ctx.targets.append(image.id)
    ctx.accepted()
    return ActionResult(
        operation="image.image.import_from_url",
        resource_type="image.image",
        resource_id=image.id,
        resource_name=image.name,
        state=image.status,
        final=False,
        detail={"note": "Glance downloads the image asynchronously; poll get_image."},
    )


REGISTRY.operation(
    OperationDescriptor(
        SERVICE,
        "image",
        "update",
        "Update image",
        "Changes image name, tags or properties.",
        Risk.LOW,
        UpdateImageArgs,
        _update,
        target=_target,
    )
)
REGISTRY.operation(
    OperationDescriptor(
        SERVICE,
        "image",
        "set_visibility",
        "Set image visibility",
        "Changes who can see and boot the image.",
        Risk.HIGH,
        VisibilityArgs,
        _set_visibility,
        target=_target,
        dependencies=_image_deps,
        consequences=(
            "public: every project in the cloud can see and boot it; private: other "
            "projects lose access, and their servers can no longer rebuild from it.",
        ),
    )
)
REGISTRY.operation(
    OperationDescriptor(
        SERVICE,
        "image",
        "set_protected",
        "Set image protection",
        "Protects the image against deletion, or removes that protection.",
        Risk.LOW,
        ProtectArgs,
        _protect,
        target=_target,
    )
)
REGISTRY.operation(
    OperationDescriptor(
        SERVICE,
        "image",
        "deactivate",
        "Deactivate image",
        "Makes the image unavailable for booting and download.",
        Risk.HIGH,
        ImageRef,
        _deactivate,
        target=_target,
        dependencies=_image_deps,
        consequences=("New servers can no longer boot from the image until it is reactivated.",),
    )
)
REGISTRY.operation(
    OperationDescriptor(
        SERVICE,
        "image",
        "reactivate",
        "Reactivate image",
        "Makes a deactivated image usable.",
        Risk.LOW,
        ImageRef,
        _reactivate,
        target=_target,
    )
)
REGISTRY.operation(
    OperationDescriptor(
        SERVICE,
        "image",
        "delete",
        "Delete image",
        "Deletes an image.",
        Risk.HIGH,
        ImageRef,
        _delete,
        target=_target,
        dependencies=_image_deps,
        consequences=(
            "The image data is deleted. Existing servers keep running; rebuilding or "
            "evacuating servers that need it may fail.",
        ),
    )
)
REGISTRY.operation(
    OperationDescriptor(
        SERVICE,
        "image",
        "import_from_url",
        "Import image from URL",
        "Creates an image that Glance downloads from an https URL (web-download).",
        Risk.MEDIUM,
        ImportArgs,
        _import,
        consequences=(
            "Glance fetches the URL from inside the cloud and stores the image (storage quota).",
        ),
    )
)
