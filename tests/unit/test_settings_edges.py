"""Settings edge cases: project and region rules, config and token files, HTTP exposure, limits."""

from __future__ import annotations

from pathlib import Path

import pytest

from openstack_mcp.config.settings import ConfigError, load_settings

HEX = "a" * 32
UUID = "0b1c2d3e-0000-4000-8000-00000000000a"


def config(tmp_path: Path, text: str) -> dict[str, str]:
    path = tmp_path / "c.yaml"
    path.write_text(text)
    return {"OPENSTACK_MCP_CONFIG": str(path)}


# --------------------------------------------------------------------------- projects and regions


def test_project_ids_accept_uuid_form_and_reject_duplicates() -> None:
    s = load_settings({"OPENSTACK_MCP_PROJECT_IDS": f"{UUID.upper()},{HEX}"})
    assert s.clouds[0].projects == (UUID, HEX)
    assert s.clouds[0].default_project == UUID
    with pytest.raises(ConfigError, match="duplicates"):
        load_settings({"OPENSTACK_MCP_PROJECT_IDS": f"{HEX},{HEX.upper()}"})


def test_at_most_100_projects() -> None:
    many = ",".join(f"{i:032x}" for i in range(101))
    with pytest.raises(ConfigError, match="at most 100"):
        load_settings({"OPENSTACK_MCP_PROJECT_IDS": many})


def test_default_region_must_be_allowed(tmp_path: Path) -> None:
    bad = "clouds:\n  - name: a\n    regions: [R1, R2]\n    default_region: R3\n"
    with pytest.raises(ConfigError, match="default_region must be one of regions"):
        load_settings(config(tmp_path, bad))
    good = "clouds:\n  - name: a\n    regions: [R1, R2]\n    default_region: R2\n"
    assert load_settings(config(tmp_path, good)).clouds[0].effective_default_region == "R2"
    alone = "clouds:\n  - name: a\n    default_region: R9\n"
    assert load_settings(config(tmp_path, alone)).clouds[0].effective_default_region == "R9"


def test_os_region_name_is_the_fallback_region() -> None:
    assert load_settings({"OS_REGION_NAME": "R7"}).clouds[0].regions == ("R7",)
    both = {"OS_REGION_NAME": "R7", "OPENSTACK_MCP_REGIONS": "R1"}
    assert load_settings(both).clouds[0].regions == ("R1",)
    assert load_settings({}).clouds[0].effective_default_region is None


def test_default_cloud_must_exist() -> None:
    with pytest.raises(ConfigError, match="default_cloud must name"):
        load_settings({"OPENSTACK_MCP_DEFAULT_CLOUD": "elsewhere"})
    s = load_settings({"OPENSTACK_MCP_CLOUD_NAME": "lab", "OPENSTACK_MCP_DEFAULT_CLOUD": "lab"})
    assert s.default_cloud_name == "lab"


# --------------------------------------------------------------------------- config file


@pytest.mark.parametrize(
    ("text", "fragment"),
    [
        ("clouds: [unclosed\n", "not valid YAML"),
        ("- just\n- a list\n", "top level must be a mapping"),
    ],
)
def test_bad_config_file(tmp_path: Path, text: str, fragment: str) -> None:
    with pytest.raises(ConfigError, match=fragment):
        load_settings(config(tmp_path, text))


def test_missing_config_file_names_the_setting_not_the_path(tmp_path: Path) -> None:
    path = tmp_path / "private-dir-name" / "c.yaml"
    with pytest.raises(ConfigError) as info:
        load_settings({"OPENSTACK_MCP_CONFIG": str(path)})
    assert "OPENSTACK_MCP_CONFIG: cannot read the file" in str(info.value)
    assert "private-dir-name" not in str(info.value)


def test_empty_config_file_falls_back_to_the_environment(tmp_path: Path) -> None:
    s = load_settings({**config(tmp_path, ""), "OS_CLOUD": "lab"})
    assert s.clouds[0].os_cloud == "lab"
    assert s.clouds[0].policy.read_only is True


# --------------------------------------------------------------------------- HTTP and tokens

REMOTE = {"OPENSTACK_MCP_TRANSPORT": "streamable-http", "OPENSTACK_MCP_HTTP_HOST": "0.0.0.0"}  # noqa: S104


@pytest.mark.parametrize("host", ["127.0.0.1", "::1", "localhost"])
def test_loopback_http_needs_no_token(host: str) -> None:
    s = load_settings(
        {"OPENSTACK_MCP_TRANSPORT": "streamable-http", "OPENSTACK_MCP_HTTP_HOST": host}
    )
    assert s.http.is_loopback
    assert s.http.bearer_token is None


def test_token_file_errors_never_show_the_path(tmp_path: Path) -> None:
    missing = tmp_path / "secret-dir" / "token"
    with pytest.raises(ConfigError) as info:
        load_settings({**REMOTE, "OPENSTACK_MCP_HTTP_BEARER_TOKEN_FILE": str(missing)})
    assert "cannot read the file" in str(info.value)
    assert "secret-dir" not in str(info.value)
    empty = tmp_path / "token"
    empty.write_text("  \n")
    with pytest.raises(ConfigError, match="the file is empty"):
        load_settings({**REMOTE, "OPENSTACK_MCP_HTTP_BEARER_TOKEN_FILE": str(empty)})


def test_token_file_wins_over_the_variable(tmp_path: Path) -> None:
    token = tmp_path / "token"
    token.write_text("from-file\n")
    s = load_settings(
        {
            **REMOTE,
            "OPENSTACK_MCP_HTTP_BEARER_TOKEN_FILE": str(token),
            "OPENSTACK_MCP_HTTP_BEARER_TOKEN": "from-variable",
        }
    )
    assert s.http.bearer_token is not None
    assert s.http.bearer_token.get_secret_value() == "from-file"
    s = load_settings({**REMOTE, "OPENSTACK_MCP_HTTP_BEARER_TOKEN": "from-variable"})
    assert s.http.bearer_token is not None
    assert s.http.bearer_token.get_secret_value() == "from-variable"


def test_http_lists_and_path() -> None:
    s = load_settings(
        {
            "OPENSTACK_MCP_HTTP_ALLOWED_HOSTS": "mcp.example.org, ,mcp2.example.org",
            "OPENSTACK_MCP_HTTP_ALLOWED_ORIGINS": "https://app.example.org",
            "OPENSTACK_MCP_HTTP_PORT": "9000",
            "OPENSTACK_MCP_HTTP_PATH": "/openstack",
        }
    )
    assert s.http.allowed_hosts == ("mcp.example.org", "mcp2.example.org")
    assert s.http.allowed_origins == ("https://app.example.org",)
    assert (s.http.port, s.http.path) == (9000, "/openstack")
    with pytest.raises(ConfigError, match=r"http\.path"):
        load_settings({"OPENSTACK_MCP_HTTP_PATH": "/../etc"})


# --------------------------------------------------------------------------- server and limits


def test_server_variables() -> None:
    s = load_settings(
        {
            "OPENSTACK_MCP_LOG_LEVEL": "info",
            "OPENSTACK_MCP_AUDIT_FILE": "/var/log/osmcp-audit.log",
            "OPENSTACK_MCP_AUDIT_READS": "yes",
            "OPENSTACK_MCP_ALLOW_INSECURE": "on",
            "OPENSTACK_MCP_API_TIMEOUT": "30",
            "OPENSTACK_MCP_REQUIRE_ELICITATION": "1",
            "OPENSTACK_MCP_ALLOW_URL_IMPORT": "off",
        }
    )
    assert s.log_level == "INFO"
    assert str(s.audit_file) == "/var/log/osmcp-audit.log"
    assert s.audit_reads is True
    profile = s.clouds[0]
    assert (profile.allow_insecure, profile.api_timeout) == (True, 30.0)
    assert profile.policy.require_elicitation is True
    assert profile.policy.allow_url_import is False


def test_limit_variables_and_their_consistency() -> None:
    s = load_settings(
        {"OPENSTACK_MCP_MAX_LIST_LIMIT": "100", "OPENSTACK_MCP_MAX_WRITES_PER_MINUTE": "0"}
    )
    assert s.limits.max_list_limit == 100
    assert s.limits.max_writes_per_minute == 0
    with pytest.raises(ConfigError, match="default_list_limit must not exceed max_list_limit"):
        load_settings(
            {"OPENSTACK_MCP_DEFAULT_LIST_LIMIT": "200", "OPENSTACK_MCP_MAX_LIST_LIMIT": "100"}
        )


def test_invalid_values_are_never_echoed() -> None:
    marker = "9999-zz-marker-zz"
    for var in (
        "OPENSTACK_MCP_HTTP_PORT",
        "OPENSTACK_MCP_CALL_TIMEOUT_SECONDS",
        "OPENSTACK_MCP_LOG_LEVEL",
    ):
        with pytest.raises(ConfigError) as info:
            load_settings({var: marker})
        assert marker not in str(info.value), var
        assert marker.upper() not in str(info.value), var
