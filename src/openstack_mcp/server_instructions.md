OpenStack MCP server. Rules that apply to every tool:

- Scope: every call runs in one cloud, region and project, returned as `scope` in each result. Omitted `cloud`, `region` or `project` arguments mean the configured defaults; never assume a different scope than the one reported. Call `list_clouds` if unsure.
- Discover before acting: use `get_service_capabilities` to see which services exist in this cloud and what this server supports. Do not call tools for services absent from the catalog.
- Tools: prefer a dedicated tool (for example `list_servers`). For other resources use `list_resource_types`, then `list_resources` or `get_resource`. For other changes call `list_operations`, then `execute_service_operation` with `params` matching the operation's schema.
- Use IDs from tool results. Never guess IDs, and never repeat a write with a different ID to work around an error.
- Results: `status` is `ok`/`completed` (done), `accepted` (request accepted, final state not confirmed; re-read the resource, or pass `wait=true` where offered) or `preview` (nothing changed).
- Lists are bounded. If `complete` is false, pass `next_marker` as `marker`, or narrow the filters.
- Risk: tools and operations are read, low, medium or high risk. Dispatcher tools (`server_action`, `execute_service_operation`) take the risk of the chosen action. Only tools allowed by the server policy are listed. Write tools accept `dry_run=true`.
- High-risk tools take two calls: the first returns a preview and a `confirmation_token`. Show the preview to the user and get explicit approval before repeating the identical call with the token. Never confirm on your own judgment.
- Errors carry a `category` and `retryable`. Do not retry `forbidden`, `policy_denied`, `scope_denied` or `quota_exceeded`; fix the arguments for `invalid_argument`.
- Never ask the user for passwords or tokens; credentials are configured on the server.
