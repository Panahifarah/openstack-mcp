"""Shared fixtures.

``fake_cloud`` serves a Keystone v3 token with a real catalog through requests-mock, so the
real openstacksdk Connection, keystoneauth session and catalog code run without a cloud.
"""

from __future__ import annotations

import logging
from collections.abc import Iterator
from dataclasses import dataclass, field
from typing import Any

import pytest
import requests_mock
from keystoneauth1.fixture import v3
from openstack import connection as os_connection

from openstack_mcp.config.settings import CloudProfile, Settings, load_settings

AUTH_URL = "https://keystone.example.com/v3"
PROJECT_A = "a" * 32
PROJECT_B = "b" * 32
USER_ID = "u" * 32
REGION = "RegionOne"

SERVICES = {
    "identity": "https://keystone.example.com/v3",
    "compute": "https://nova.example.com/v2.1",
    "network": "https://neutron.example.com",
    "image": "https://glance.example.com",
    "block-storage": f"https://cinder.example.com/v3/{PROJECT_A}",
    "placement": "https://placement.example.com",
    "load-balancer": "https://octavia.example.com",
    "dns": "https://designate.example.com",
    "orchestration": f"https://heat.example.com/v1/{PROJECT_A}",
    "object-store": f"https://swift.example.com/v1/AUTH_{PROJECT_A}",
    "key-manager": "https://barbican.example.com",
    "shared-file-system": f"https://manila.example.com/v2/{PROJECT_A}",
    "baremetal": "https://ironic.example.com",
    "container-infrastructure-management": "https://magnum.example.com/v1",
    "database": f"https://trove.example.com/v1.0/{PROJECT_A}",
    "instance-ha": "https://masakari.example.com/v1",
    "accelerator": "https://cyborg.example.com/v2",
    "workflow": "https://mistral.example.com/v2",
    "message": "https://zaqar.example.com/v2",
    "alarming": "https://aodh.example.com",
    "infra-optim": "https://watcher.example.com",
    "container": "https://zun.example.com/container/v1",
    "reservation": "https://blazar.example.com/reservation/v1",
    "rating": "https://cloudkitty.example.com",
}


@dataclass
class FakeCloud:
    mocker: requests_mock.Mocker
    project_id: str = PROJECT_A
    roles: list[str] = field(default_factory=lambda: ["reader", "member"])
    auth_calls: int = 0

    def token(self) -> dict[str, Any]:
        token = v3.Token(
            user_id=USER_ID,
            user_name="tester",
            project_id=self.project_id,
            project_name="demo",
            project_domain_id="default",
        )
        for role in self.roles:
            token.add_role(name=role)
        for stype, url in SERVICES.items():
            svc = token.add_service(stype, name=stype)
            svc.add_standard_endpoints(public=url, internal=url, admin=url, region=REGION)
        return dict(token)

    def install(self) -> None:
        def auth(request: Any, context: Any) -> dict[str, Any]:
            self.auth_calls += 1
            context.headers["X-Subject-Token"] = "fake-token-" + "x" * 20
            context.status_code = 201
            return self.token()

        self.mocker.post(f"{AUTH_URL}/auth/tokens", json=auth)

    def connection_factory(self, profile: CloudProfile, region: str | None) -> Any:
        return os_connection.Connection(
            auth_type="v3password",
            auth_url=AUTH_URL,
            username="tester",
            password="not-a-real-password",
            user_domain_id="default",
            project_id=self.project_id,
            region_name=region or REGION,
        )


@pytest.fixture
def fake_cloud() -> Iterator[FakeCloud]:
    with requests_mock.Mocker() as mocker:
        cloud = FakeCloud(mocker)
        cloud.install()
        yield cloud


def make_settings(**overrides: Any) -> Settings:
    data: dict[str, Any] = {"clouds": [{"name": "test"}]}
    data.update(overrides)
    return Settings.model_validate(data)


@pytest.fixture
def settings() -> Settings:
    return make_settings()


@pytest.fixture
def env_settings() -> Settings:
    return load_settings({"OS_CLOUD": "test"})


@pytest.fixture(autouse=True)
def _quiet_audit() -> Iterator[None]:
    """Keep audit output out of test logs unless a test captures it."""
    logger = logging.getLogger("openstack_mcp.audit")
    handlers = list(logger.handlers)
    for h in handlers:
        logger.removeHandler(h)
    logger.addHandler(logging.NullHandler())
    yield
    logger.handlers = handlers


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


@pytest.fixture(autouse=True)
def _strict_sdk_queries(monkeypatch: pytest.MonkeyPatch) -> None:
    """Make openstacksdk reject query keys it does not know.

    ``Resource.list`` discards unknown keys silently, so a filter or a project pin with a wrong
    name would widen a listing without any error. In tests every unknown key fails.
    """
    from openstack import resource

    original = resource.QueryParameters._validate

    def strict(
        self: Any, query: Any, base_path: Any = None, allow_unknown_params: bool = False
    ) -> Any:
        return original(self, query, base_path, allow_unknown_params=False)

    monkeypatch.setattr(resource.QueryParameters, "_validate", strict)
