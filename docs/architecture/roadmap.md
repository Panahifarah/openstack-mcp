# Roadmap

Each phase ends with passing tests and updated [implementation status](../implementation-status.md). Phases after 2
can partly overlap.

| Phase | Scope | Exit criteria |
|---|---|---|
| 0 | Repository inspection | Done: new repository created next to the reference clone |
| 1 | Research and architecture | Competitive analysis, capability matrix, architecture, ADRs, security model, roadmap |
| 2 | Core foundation | Settings and cloud profiles; connection manager; scope resolution; error normalization; pagination; policy, confirmation, audit, redaction; executor; tool registry; low-level MCP server over stdio and Streamable HTTP; context tools; unit + MCP in-memory tests |
| 3 | Core services | Keystone, Nova, Neutron, Glance, Cinder, Placement: resource descriptors, operations, high-level tools; fixture-based unit tests; first DevStack integration job |
| 4 | Extended services | SDK-proxied services first (Swift, Octavia, Designate, Heat, Barbican, Manila, Ironic, Magnum, Trove, Masakari, Cyborg, Mistral, Zaqar), then adapter-only services through declared REST operations (Aodh, Watcher, CloudKitty, Zun, Blazar; Tacker, Freezer and Adjutant deferred, see [deferred services](../services/README.md#deferred-services)) |
| 5 | Advanced API coverage | Declared-REST mechanism hardened; pinned code generator specs; validation and coverage scripts; microversion-specific operations beyond SDK maxima |
| 6 | Hardening | Elicitation-based confirmation; HTTP bearer and OAuth resource-server mode; rate limiting; response limits per tool; fuzzing of inputs; security tests |
| 7 | Testing and compatibility | DevStack matrix (2026.1, 2026.2, master) per service family; client checks (Claude Code, Claude Desktop, VS Code); compatibility report |
| 8 | Release engineering | PyPI via trusted publishing, OCI image (non-root, read-only rootfs), MCP Registry `server.json`, Claude Desktop bundle, SemVer, changelog automation |

## Major technical risks

| Risk | Impact | Mitigation |
|---|---|---|
| SDK typed resources lag server microversions (Nova 2.100 vs 2.104, Cinder 3.65 vs 3.71, Manila 2.82 vs 2.99) | Newer fields or actions unreachable | Declared REST operations with explicit microversion; per-endpoint discovery |
| Thread-safety of shared `Connection` undocumented | Rare races under concurrency | Per-scope semaphore; one connection per scope; stress test |
| Client elicitation support uneven | Confirmation may rely only on model + client prompts | Two-phase token always; document behaviour per client; verify live |
| MCP spec moved to a stateless protocol on 2026-07-28; SDK 2.x is young | API churn in `mcp` | Pin `<3`; protocol layer is thin; in-memory protocol tests both eras |
| Deployment policy differences | Tools fail with 403 on some clouds | Report `forbidden` precisely; document typical roles; capability discovery reports `unauthorized` |
| Breadth vs testability: about 30 services, few testable in CI | Untested code paths | Status per service only from evidence; adapter-only services labelled "Implemented, live unverified" until checked |
| Optional services absent from DevStack defaults | No integration coverage | Per-service DevStack jobs with `enabled_services`, run on schedule or by label |
| `/home` disk and CI runner limits for DevStack | Slow or failed integration jobs | Run DevStack on GitHub-hosted runners or a throwaway VM, never the workstation |
