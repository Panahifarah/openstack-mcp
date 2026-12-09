# Messaging (Zaqar)

Status: **Unit Tested** against mocked API responses with the real openstacksdk. **Not yet tested against a live
cloud**, and not enabled in the DevStack job. See [implementation status](../implementation-status.md).

- API: Messaging v2.
- Adapter: `src/openstack_mcp/services/message.py`. No dedicated tools; use the generic tools.
- Toolset name: `message`.

## Resources

Read with `list_resources` / `get_resource` (`resource` = the key below) or the dedicated tools.

| Resource | Description | Get by ID | Markers | Parent (`parent_id`) | Typical role | Filters |
|---|---|---|---|---|---|---|
| `message.queue` | Message queues of the project (no messages). | yes | yes | — | reader | — |
| `message.subscription` | Subscriptions of one queue: scheme and TTL only. | no | no | `queue_name` | reader | — |

## Operations

None: this adapter is read-only.

## Behaviour

- Read-only.
- **No messages, no subscriber addresses.** Message bodies are never read. A subscriber is usually a webhook URL or an
  e-mail address and can carry tokens, so only its scheme is returned, and subscription options are not returned.

## Known limitations

- Not live tested. No queue or subscription management, posting or claiming.
