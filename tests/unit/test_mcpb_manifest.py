"""The Claude Desktop bundle manifest stays consistent with the package and the settings."""

from __future__ import annotations

import json
import re
import tomllib
from pathlib import Path
from typing import Any

from openstack_mcp.config.settings import load_settings

ROOT = Path(__file__).resolve().parents[2]
MANIFEST: dict[str, Any] = json.loads((ROOT / "mcpb" / "manifest.json").read_text())
PLACEHOLDER = re.compile(r"\$\{user_config\.([a-z_]+)\}")


def _semver(pep440: str) -> str:
    """0.1.0 -> 0.1.0; 0.1.0.dev0 -> 0.1.0-dev.0; 0.1.0rc1 -> 0.1.0-rc.1."""
    m = re.fullmatch(r"(\d+\.\d+\.\d+)(?:\.?(dev|a|b|rc)(\d+))?", pep440)
    assert m, pep440
    base, tag, num = m.groups()
    return base if tag is None else f"{base}-{tag}.{num}"


def test_version_matches_the_package() -> None:
    project = tomllib.loads((ROOT / "pyproject.toml").read_text())["project"]
    assert MANIFEST["version"] == _semver(project["version"])
    assert MANIFEST["name"] == project["name"]
    assert MANIFEST["license"] == project["license"]


def test_uv_server_runs_the_locked_console_script() -> None:
    server = MANIFEST["server"]
    assert MANIFEST["manifest_version"] == "0.4"
    assert server["type"] == "uv"
    assert (ROOT / server["entry_point"]).is_file()
    args = server["mcp_config"]["args"]
    assert args[-1] == "openstack-mcp"
    assert "--frozen" in args  # install exactly uv.lock, never re-resolve on the user's machine


def test_placeholders_and_defaults_load_as_settings(tmp_path: Path) -> None:
    options = MANIFEST["user_config"]
    env = MANIFEST["server"]["mcp_config"]["env"]
    used = {name for value in env.values() for name in PLACEHOLDER.findall(value)}
    assert used == set(options), "every option is used, and only declared options are"
    for name, option in options.items():
        assert option.get("required") or "default" in option, name

    # The values the host would substitute for a user who only fills in the required fields.
    clouds = tmp_path / "clouds.yaml"
    clouds.write_text("clouds:\n  lab:\n    auth: {auth_url: 'https://keystone.example.com/v3'}\n")
    answers = {"clouds_yaml": str(clouds), "cloud": "lab"}
    values = {
        k: str(answers.get(k, o.get("default"))).lower()
        if isinstance(o.get("default"), bool)
        else str(answers.get(k, o.get("default")))
        for k, o in options.items()
    }
    resolved = {k: PLACEHOLDER.sub(lambda m: values[m.group(1)], v) for k, v in env.items()}
    settings = load_settings(resolved)
    (profile,) = settings.profiles.values()
    assert profile.policy.read_only is True
    assert profile.policy.max_risk.name == "READ"
    assert "OS_PASSWORD" not in env  # credentials stay in clouds.yaml / secure.yaml
