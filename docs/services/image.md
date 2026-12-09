# Image (Glance)

Status: **Unit Tested** against mocked API responses with the real openstacksdk. **Not yet tested against a live
cloud.** See [implementation status](../implementation-status.md).

- API: Image v2.
- Adapter: `src/openstack_mcp/services/image.py`; dedicated tools: `src/openstack_mcp/tools/services.py`.
- Toolset name: `image`.

## Dedicated tools

| Tool | Risk | Backed by |
|---|---|---|
| `list_images`, `get_image` | read | `image.image` |
| `delete_image` | high | `image.image.delete` |

## Resources

Read with `list_resources` / `get_resource` (`resource` = the key below) or the dedicated tools.

| Resource | Description | Get by ID | Markers | Parent (`parent_id`) | Typical role | Filters |
|---|---|---|---|---|---|---|
| `image.image` | Images the project can use: its own, public, community and shared. | yes | yes | — | reader | `name`, `visibility`, `status`, `tag`, `sort_key`, `sort_dir` |

## Operations

Run with `execute_service_operation` (`operation` = the key below, `params` = the parameters) or the dedicated tools.

| Operation | Risk | Typical role | Parameters | Consequences shown in the preview |
|---|---|---|---|---|
| `image.image.deactivate` | high | member | `image_id` | New servers can no longer boot from the image until it is reactivated. |
| `image.image.delete` | high | member | `image_id` | The image data is deleted. Existing servers keep running; rebuilding or evacuating servers that need it may fail. |
| `image.image.import_from_url` | medium | member | `name`, `url`, `disk_format`, `container_format`, `min_disk`, `min_ram` | Glance fetches the URL from inside the cloud and stores the image (storage quota). |
| `image.image.reactivate` | low | member | `image_id` | Makes a deactivated image usable. |
| `image.image.set_protected` | low | member | `image_id`, `protected` | Protects the image against deletion, or removes that protection. |
| `image.image.set_visibility` | high | member | `image_id`, `visibility` | public: every project in the cloud can see and boot it; private: other projects lose access, and their servers can no longer rebuild from it. |
| `image.image.update` | low | member | `image_id`, `name`, `min_disk`, `min_ram`, `os_distro`, `os_version`, `tags` | Changes image name, tags or properties. |

## Behaviour

- **Visibility.** Glance returns other projects' private images to an admin credential. Listings keep only images
  the project can use: its own, public, community and shared ones. `get_image` refuses another project's
  private image with `scope_denied`. Filtering happens after the API call, so for an admin credential one result
  page may take several Glance pages to fill.
- **No storage locations.** `locations` and `direct_url` are never returned; they can expose backend storage URLs.
- **URL import** (`import_from_url`, web-download) lets Glance fetch a URL from inside the cloud. It is refused
  with `policy_denied` unless the cloud profile sets `policy.allow_url_import`
  (`OPENSTACK_MCP_ALLOW_URL_IMPORT=true`). Even then only `https` URLs without credentials are accepted. Glance's
  own web-download allowlist still applies. The server first reads `/v2/info/import`: a cloud that does not offer
  `web-download` gets `unsupported` and no image is created. If Glance rejects the import request, the queued image
  record is deleted again; if that deletion fails, the error names the image to delete. An accepted import is
  `accepted`, not final: poll `get_image` until it is `active`.
- Changing visibility, deactivating and deleting are HIGH. Their previews state the visibility and status, warn
  when the image is protected, and count the project's servers that were booted from the image. Every operation
  refuses an image owned by another project, public ones included.

## Known limitations

- Live tested only for image listing (2026-12-09); the operations, URL import included, are unit tested against
  mocked responses. Image upload from local data, image members (sharing), and multi-store operations are not
  implemented.
