"""TLS policy of the real connection factory (clouds.yaml and OS_* loading, no network)."""

from pathlib import Path

import pytest

from openstack_mcp.config.settings import CloudProfile
from openstack_mcp.core.connection import default_connection_factory
from openstack_mcp.core.errors import ErrorCategory, ToolError

CLOUDS = """
clouds:
  plain:
    auth: {auth_url: "http://keystone.example.com/v3", username: u, password: p,
           project_id: %(p)s, user_domain_id: default}
  noverify:
    verify: false
    auth: {auth_url: "https://keystone.example.com/v3", username: u, password: p,
           project_id: %(p)s, user_domain_id: default}
  good:
    cacert: /nonexistent/ca.pem
    region_name: R1
    auth: {auth_url: "https://keystone.example.com/v3", username: u, password: p,
           project_id: %(p)s, user_domain_id: default}
""".replace("%(p)s", "a" * 32)


@pytest.fixture
def clouds_yaml(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    path = tmp_path / "clouds.yaml"
    path.write_text(CLOUDS)
    monkeypatch.setenv("OS_CLIENT_CONFIG_FILE", str(path))
    for var in ("OS_CLOUD", "OS_AUTH_URL", "OS_PASSWORD", "OS_USERNAME"):
        monkeypatch.delenv(var, raising=False)
    return path


@pytest.mark.parametrize("cloud", ["plain", "noverify"])
def test_insecure_transport_refused(clouds_yaml: Path, cloud: str) -> None:
    profile = CloudProfile(name="x", os_cloud=cloud)
    with pytest.raises(ToolError) as info:
        default_connection_factory(profile, None)
    assert info.value.category == ErrorCategory.NOT_CONFIGURED
    assert "TLS" in info.value.message


def test_insecure_transport_allowed_explicitly(clouds_yaml: Path) -> None:
    profile = CloudProfile(name="x", os_cloud="plain", allow_insecure=True)
    conn = default_connection_factory(profile, None)
    assert conn.config.config["auth"]["auth_url"].startswith("http://")


def test_secure_cloud_and_region(clouds_yaml: Path) -> None:
    profile = CloudProfile(name="x", os_cloud="good", api_timeout=12)
    conn = default_connection_factory(profile, "R1")
    assert conn.config.get_region_name() == "R1"
    assert float(conn.config.config["api_timeout"]) == 12  # the SDK stores it formatted


def test_environment_credentials(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("OS_CLIENT_CONFIG_FILE", str(tmp_path / "missing.yaml"))
    monkeypatch.setenv("OS_AUTH_URL", "https://keystone.example.com/v3")
    monkeypatch.setenv("OS_USERNAME", "u")
    monkeypatch.setenv("OS_PASSWORD", "p")
    monkeypatch.setenv("OS_PROJECT_ID", "a" * 32)
    monkeypatch.setenv("OS_USER_DOMAIN_ID", "default")
    conn = default_connection_factory(CloudProfile(name="x"), None)
    assert conn.config.config["auth"]["username"] == "u"
