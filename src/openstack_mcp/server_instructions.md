OpenStack MCP server. Rules that apply to every tool:

- Scope: every call runs in one cloud, region and project, returned as `scope` in each result. Omitted `cloud`, `region` or `project` arguments mean the configured defaults; never assume a different scope than the one reported. Call `list_clouds` if unsure.
- Discover before acting: use `get_service_capabilities` to see which services exist in this cloud and what this server supports. Do not call tools for services absent from the catalog.
- Results: `status` is `ok`/`completed` (done), `accepted` (request accepted, final state not confirmed; re-read the resource) or `preview` (nothing changed).
- Lists are bounded. If `complete` is false, pass `next_marker` as `marker`, or narrow the filters.
- Risk: tools are read, low, medium or high risk. Only tools allowed by the server policy are listed. Write tools accept `dry_run=true`.
- High-risk tools take two calls: the first returns a preview and a `confirmation_token`. Show the preview to the user and get explicit approval before repeating the identical call with the token. Never confirm on your own judgment.
- Errors carry a `category` and `retryable`. Do not retry `forbidden`, `policy_denied`, `scope_denied` or `quota_exceeded`; fix the arguments for `invalid_argument`.
- Never ask the user for passwords or tokens; credentials are configured on the server.
