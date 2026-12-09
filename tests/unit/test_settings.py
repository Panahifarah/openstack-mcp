from pathlib import Path

import pytest

from openstack_mcp.config.settings import ConfigError, load_settings
from openstack_mcp.security.policy import Risk


def test_defaults_are_read_only() -> None:
    s = load_settings({})
    assert s.transport == "stdio"
    assert s.clouds[0].policy.read_only is True
    assert s.clouds[0].policy.effective_max_risk == Risk.READ
    assert s.clouds[0].os_cloud is None


def test_env_profile() -> None:
    s = load_settings(
        {
            "OS_CLOUD": "prod",
            "OPENSTACK_MCP_REGIONS": "RegionOne, RegionTwo",
            "OPENSTACK_MCP_PROJECT_IDS": "A" * 32,
            "OPENSTACK_MCP_READ_ONLY": "false",
            "OPENSTACK_MCP_MAX_RISK": "medium",
        }
    )
    p = s.clouds[0]
    assert p.os_cloud == "prod"
    assert p.regions == ("RegionOne", "RegionTwo")
    assert p.effective_default_region == "RegionOne"
    assert p.projects == ("a" * 32,)  # normalized to lower case
    assert p.policy.effective_max_risk == Risk.MEDIUM


@pytest.mark.parametrize(
    ("env", "fragment"),
    [
        ({"OPENSTACK_MCP_MAX_RISK": "high"}, "read_only is true"),
        ({"OPENSTACK_MCP_READ_ONLY": "false"}, "read_only is false"),
        ({"OPENSTACK_MCP_PROJECT_IDS": "demo"}, "project IDs"),
        ({"OPENSTACK_MCP_READ_ONLY": "maybe"}, "true or false"),
        ({"OPENSTACK_MCP_MAX_RISK": "extreme", "OPENSTACK_MCP_READ_ONLY": "false"}, "risk"),
        ({"OPENSTACK_MCP_TOOLSETS": "compute,teleport"}, "unknown toolsets"),
    ],
)
def test_invalid_settings(env: dict[str, str], fragment: str) -> None:
    with pytest.raises(ConfigError) as info:
        load_settings(env)
    assert fragment in str(info.value)


def test_remote_http_requires_bearer_token() -> None:
    with pytest.raises(ConfigError, match="bearer token"):
        load_settings(
            {"OPENSTACK_MCP_TRANSPORT": "streamable-http", "OPENSTACK_MCP_HTTP_HOST": "0.0.0.0"}  # noqa: S104
        )


def test_bearer_token_from_file_is_secret(tmp_path: Path) -> None:
    secret = "s3cr3t-value-that-must-not-leak"
    token_file = tmp_path / "token"
    token_file.write_text(secret + "\n")
    s = load_settings(
        {
            "OPENSTACK_MCP_TRANSPORT": "streamable-http",
            "OPENSTACK_MCP_HTTP_HOST": "0.0.0.0",  # noqa: S104
            "OPENSTACK_MCP_HTTP_BEARER_TOKEN_FILE": str(token_file),
        }
    )
    assert s.http.bearer_token is not None
    assert s.http.bearer_token.get_secret_value() == secret
    assert secret not in repr(s)
    assert secret not in str(s.model_dump())


def test_errors_never_echo_values(tmp_path: Path) -> None:
    secret = "zz-very-secret-zz"
    cfg = tmp_path / "c.yaml"
    cfg.write_text(f"clouds:\n  - name: test\n    projects: ['{secret}']\n")
    with pytest.raises(ConfigError) as info:
        load_settings({"OPENSTACK_MCP_CONFIG": str(cfg)})
    assert secret not in str(info.value)


def test_yaml_multi_cloud(tmp_path: Path) -> None:
    cfg = tmp_path / "c.yaml"
    cfg.write_text(
        """
default_cloud: lab
clouds:
  - name: prod
    os_cloud: prod
  - name: lab
    os_cloud: lab
    regions: [R1]
    policy: {read_only: false, max_risk: high}
toolsets: [compute, network]
"""
    )
    s = load_settings({"OPENSTACK_MCP_CONFIG": str(cfg)})
    assert s.default_cloud_name == "lab"
    assert s.profiles["prod"].policy.effective_max_risk == Risk.READ
    assert s.profiles["lab"].policy.effective_max_risk == Risk.HIGH
    assert s.toolsets == frozenset({"compute", "network"})


def test_duplicate_cloud_names(tmp_path: Path) -> None:
    cfg = tmp_path / "c.yaml"
    cfg.write_text("clouds:\n  - name: a\n  - name: a\n")
    with pytest.raises(ConfigError, match="unique"):
        load_settings({"OPENSTACK_MCP_CONFIG": str(cfg)})


def test_unknown_keys_rejected(tmp_path: Path) -> None:
    cfg = tmp_path / "c.yaml"
    cfg.write_text("clouds:\n  - name: a\n    password: x\n")
    with pytest.raises(ConfigError, match="password"):
        load_settings({"OPENSTACK_MCP_CONFIG": str(cfg)})


def test_http_stateless_switch() -> None:
    assert load_settings({}).http.stateless is True
    assert load_settings({"OPENSTACK_MCP_HTTP_STATELESS": "false"}).http.stateless is False
    with pytest.raises(ConfigError):
        load_settings({"OPENSTACK_MCP_HTTP_STATELESS": "maybe"})


def test_unreadable_clouds_yaml_is_reported(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    import os

    from openstack_mcp.__main__ import warn_unreadable_cloud_configs

    cfg = tmp_path / "clouds.yaml"
    cfg.write_text("clouds: {}\n")
    assert warn_unreadable_cloud_configs({"OS_CLIENT_CONFIG_FILE": str(cfg)}) == []
    cfg.chmod(0)
    try:
        if os.access(cfg, os.R_OK):  # root ignores modes
            pytest.skip("running as root")
        assert warn_unreadable_cloud_configs({"OS_CLIENT_CONFIG_FILE": str(cfg)}) == [str(cfg)]
        assert "not readable" in caplog.text
    finally:
        cfg.chmod(0o600)
