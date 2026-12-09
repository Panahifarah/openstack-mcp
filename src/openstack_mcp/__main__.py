"""Command-line entry point.

Configuration is read from the environment (see docs/configuration.md); command-line flags
only override the transport. Stdout is reserved for the MCP stdio transport.
"""

from __future__ import annotations

import argparse
import hmac
import logging
import os
import signal
import sys
import threading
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


def warn_unreadable_cloud_configs(env: Any) -> list[str]:
    """Warn about clouds.yaml files that exist but cannot be read.

    openstacksdk skips them silently, and calls then fail as "credentials missing". Typical cause:
    a mode-600 file mounted into the container, whose user differs from the file's owner.
    """
    candidates = [env.get("OS_CLIENT_CONFIG_FILE"), "/etc/openstack/clouds.yaml", "clouds.yaml"]
    home = env.get("HOME")
    if home:
        candidates.append(os.path.join(home, ".config", "openstack", "clouds.yaml"))
    unreadable = [p for p in candidates if p and os.path.isfile(p) and not os.access(p, os.R_OK)]
    for path in unreadable:
        log.warning(
            "%s exists but is not readable by uid %d; openstacksdk will ignore it. In a container,"
            " run as the file's owner (--user) or make it readable to the container user.",
            path,
            os.getuid(),
        )
    return unreadable


def _stdio_terminator(app: Application) -> Any:
    """SIGTERM handler for stdio mode.

    As PID 1 in a container SIGTERM is ignored unless handled, and clients also stop stdio servers
    with it. A graceful unwind is not possible: the transport reads stdin in a worker thread that
    nothing can interrupt, so asyncio's shutdown would wait for it forever. Close the OpenStack
    connections, flush logs (the audit trail included) and exit at once. An in-flight call is cut
    off, as with any termination. uvicorn handles signals itself in HTTP mode.
    """

    def terminate(signum: int, frame: Any) -> None:
        log.info("SIGTERM received: closing connections and exiting")
        # In a helper thread with a deadline: the handler runs on the main thread, which may hold
        # the connection manager's (non-reentrant) lock at this moment.
        closer = threading.Thread(target=app.close, daemon=True)
        closer.start()
        closer.join(timeout=3)
        logging.shutdown()
        os._exit(0)

    return terminate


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
    warn_unreadable_cloud_configs(os.environ)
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
            signal.signal(signal.SIGTERM, _stdio_terminator(app))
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
