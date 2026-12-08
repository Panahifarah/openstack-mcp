# Testing

```sh
uv sync                     # dev dependencies included
uv run pytest               # all unit, security and MCP tests
uv run pytest --cov         # with line + branch coverage
uv run ruff check && uv run ruff format --check && uv run mypy src
```

## Layers

| Directory | What | Needs a cloud |
|---|---|---|
| `tests/unit/` | Settings, scope, pagination, errors, executor, context tools; Nova and Keystone tools against mocked API responses; tool catalog invariants at every policy level | No |
| `tests/security/` | Confirmation tokens, log redaction, TLS policy of the real `clouds.yaml` loader, CLI output hygiene | No |
| `tests/mcp/` | The server as MCP clients see it: in-process for both protocol eras, plus stdio and Streamable HTTP subprocesses | No |
| `tests/integration/` | Against a real OpenStack (Phase 3). Marked `integration`, and skipped unless `OS_CLOUD` names a **disposable** cloud | Yes |
| `tests/compatibility/` | Per-service compatibility matrix (Phase 7) | Yes |

## Fake cloud

`tests/conftest.py::fake_cloud` serves a Keystone v3 token with a full catalog through `requests-mock`, using
keystoneauth's own token fixture. That means the real openstacksdk `Connection`, keystoneauth session, catalog lookup
and error classes all run. Service responses are registered per test with `fake_cloud.mocker.get(...)`.

Mocked tests prove only that our code handles a response *shape*. They do not prove compatibility with a real cloud.
`docs/implementation-status.md` keeps the two kinds of evidence separate.

## Integration tests (planned)

- **Local:** DevStack in a throwaway VM, never on a workstation. DevStack changes the host substantially.
- **CI:** [`gophercloud/devstack-action`](https://github.com/gophercloud/devstack-action) on `ubuntu-24.04`, with
  `enabled_services` chosen per service family. It runs on a schedule and on a label, against `stable/2026.1`,
  `stable/2026.2` and `master`.
- Standard runs never need production credentials.
