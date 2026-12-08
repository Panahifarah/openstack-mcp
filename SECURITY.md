# Security policy

## Reporting a vulnerability

Do not open public issues for security problems. Use the hosting platform's private vulnerability reporting
(for example "Report a vulnerability" on GitHub) once the repository is published. Include the version or commit,
the configuration involved (no credentials), and steps to reproduce.

## Supported versions

Pre-release: only the latest commit on `main` receives fixes.

## Design

The threat model, trust boundaries and controls are in
[docs/security/security-model.md](docs/security/security-model.md). In short: OpenStack RBAC is the authoritative
boundary; this server adds read-only defaults, risk tiers, scope allowlists, confirmation for high-risk operations,
audit events, TLS enforcement and secret redaction as defence in depth.
