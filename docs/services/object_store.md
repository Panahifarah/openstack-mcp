# Object Storage (Swift)

Status: **Unit Tested** against mocked API responses with the real openstacksdk. **Not yet tested against a live
cloud**, and not enabled in the DevStack job yet. See [implementation status](../implementation-status.md).

- API: Object Storage v1.
- Adapter: `src/openstack_mcp/services/object_store.py`; dedicated tools: `src/openstack_mcp/tools/extended.py`.
- Toolset name: `object_store`.

## Dedicated tools

| Tool | Risk | Backed by |
|---|---|---|
| `list_containers`, `list_objects` | read | `object-store.container`, `object-store.object` |

## Resources

Read with `list_resources` / `get_resource` (`resource` = the key below) or the dedicated tools.

| Resource | Description | Get by ID | Markers | Parent (`parent_id`) | Typical role | Filters |
|---|---|---|---|---|---|---|
| `object-store.container` | Containers of the project's account. | yes | yes | — | reader | `prefix` |
| `object-store.object` | Objects of one container (metadata only, never content). | yes | yes | `container` | reader | `prefix`, `delimiter` |

## Operations

Run with `execute_service_operation` (`operation` = the key below, `params` = the parameters). There
are no dedicated write tools for this service, which keeps the tool listing small; `list_operations` describes each
one with its JSON Schema.

| Operation | Risk | Typical role | Parameters | Consequences shown in the preview |
|---|---|---|---|---|
| `object-store.container.create` | low | member | `container` | — |
| `object-store.container.delete` | high | member | `container` | The container and its ACLs and metadata are deleted. |
| `object-store.object.delete` | high | member | `container`, `object` | The object is deleted permanently unless the container keeps versions. |

## Behaviour

- **Metadata only.** Object content is never read or written, and custom object metadata is not returned. Container
  details include the read and write ACLs, so a public container (`.r:*`) is visible.
- **Nothing that publishes data.** No operation changes ACLs, temp URL keys or account metadata.
- The Swift account is the project, so calls cannot leave the scope.
- **Names.** Object names may contain `/`. Names that start with `/`, contain `.` or `..` segments, `%`, `?`, `#` or
  control characters are refused. Container names cannot contain `/`.
- Deleting a container shows its object count and size. Swift refuses to delete a container that still has objects.

## Known limitations

- Not live tested. `list_objects`' `container` argument uses the shared ID pattern (letters, digits and `_.:@-`), and
  `get_resource` cannot fetch an object whose name contains `/`; `list_objects` with `prefix` lists it. No uploads,
  downloads, copies, large objects, versioning settings or account details yet.
