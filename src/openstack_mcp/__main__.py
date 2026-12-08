"""Command-line entry point.

Configuration is read from the environment (see docs/configuration.md); command-line flags
only override the transport. Stdout is reserved for the MCP stdio transport.
"""

from __future__ import annotations

import argparse
import hmac
import logging
import sys
from typing import Any

import anyio

from openstack_mcp import __version__
from openstack_mcp.app import Application, build_application
from openstack_mcp.config.settings import ConfigError, Settings, load_settings
from openstack_mcp.security.audit import configure_audit
from openstack_mcp.security.redaction import configure_logging

log = logging.getLogger("openstack_mcp")


async def _run_stdio(app: Application) -> None:
    from mcp.server.stdio import stdio_server

    async with stdio_server() as (read_stream, write_stream):
        await app.server.run(read_stream, write_stream, app.server.create_initialization_options())


class StaticBearerVerifier:
    """Verifies a single shared bearer token (constant-time comparison)."""

    def __init__(self, token: str) -> None:
        self._token = token.encode()

    async def verify_token(self, token: str) -> Any:
        from mcp.server.auth.provider import AccessToken

        if hmac.compare_digest(token.encode(), self._token):
            # "static" labels the verified token record; it is not a credential.
            return AccessToken(token="static", client_id="openstack-mcp-client", scopes=[])  # noqa: S106
        return None


async def _run_http(app: Application) -> None:
    import uvicorn
    from mcp.server.auth.settings import AuthSettings
    from mcp.server.transport_security import TransportSecuritySettings

    http = app.settings.http
    allowed_hosts = list(http.allowed_hosts) or [
        f"{http.host}:{http.port}",
        f"localhost:{http.port}",
    ]
    security = TransportSecuritySettings(
        enable_dns_rebinding_protection=True,
        allowed_hosts=allowed_hosts,
        allowed_origins=list(http.allowed_origins),
    )
    kwargs: dict[str, Any] = {}
    if http.bearer_token is not None:
        base = f"http://{http.host}:{http.port}"
        kwargs["token_verifier"] = StaticBearerVerifier(http.bearer_token.get_secret_value())
        kwargs["auth"] = AuthSettings(
            issuer_url=base,
            resource_server_url=f"{base}{http.path}",
        )
    starlette_app = app.server.streamable_http_app(
        streamable_http_path=http.path,
        stateless_http=http.stateless,
        transport_security=security,
        host=http.host,
        **kwargs,
    )
    config = uvicorn.Config(
        starlette_app,
        host=http.host,
        port=http.port,
        log_level=app.settings.log_level.lower(),
        log_config=None,
    )
    await uvicorn.Server(config).serve()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="openstack-mcp", description=__doc__)
    parser.add_argument("--transport", choices=["stdio", "streamable-http"])
    parser.add_argument("--check-config", action="store_true", help="validate settings and exit")
    parser.add_argument("--version", action="version", version=__version__)
    ns = parser.parse_args(argv)

    try:
        settings: Settings = load_settings()
        if ns.transport:
            settings = Settings.model_validate({**settings.model_dump(), "transport": ns.transport})
    except ConfigError as exc:
        print(f"openstack-mcp: {exc}", file=sys.stderr)
        return 2
    except Exception as exc:  # noqa: BLE001 - startup validation of overrides
        print(f"openstack-mcp: invalid configuration ({type(exc).__name__})", file=sys.stderr)
        return 2

    configure_logging(settings.log_level)
    configure_audit(settings.audit_file)
    app = build_application(settings)
    if ns.check_config:
        print(
            f"configuration ok: {len(settings.clouds)} cloud profile(s), "
            f"{len(app.catalog.specs)} tools",
            file=sys.stderr,
        )
        return 0
    log.info("starting %s transport with %d tools", settings.transport, len(app.catalog.specs))
    try:
        if settings.transport == "stdio":
            anyio.run(_run_stdio, app)
        else:
            anyio.run(_run_http, app)
    except KeyboardInterrupt:
        pass
    finally:
        app.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
