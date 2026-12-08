# Contributing

1. `uv sync`, then make the change with tests.
2. `uv run ruff check && uv run ruff format --check && uv run mypy src && uv run pytest` must pass.
3. Update `docs/implementation-status.md` from evidence you actually produced. Mocked tests are "Unit Tested";
   never mark something "Integration Tested" or "Verified" without a real cloud run.
4. Record significant design changes as a new ADR in `docs/architecture/design-decisions.md`.
5. Keep `src/openstack_mcp/server_instructions.md` under 4 KiB and limited to cross-tool rules.

Rules that are not negotiable: no shell or subprocess calls to OpenStack CLIs, no arbitrary URL or HTTP tools, no
TLS verification disabled by default, no secrets in logs, results or configuration, and no tool that reports success
for work it did not do.

Commits follow Conventional Commits (`feat:`, `fix:`, `docs:`, `test:`, `chore:`).
