"""Schema-driven fuzzing of every tool's arguments (Phase 6), seeded and dependency-free.

For each tool registered at the highest policy level, arguments are generated from its input
JSON Schema, mixing plausible values with hostile ones (path traversal, URLs, query and fragment
characters, shell metacharacters, NUL, very long strings, wrong types, unknown fields). Every
OpenStack request is recorded by the fake cloud. Invariants:

1. The executor returns a result for every input; it never raises.
2. No input produces an ``internal`` error (an unhandled exception).
3. Requests go only to catalog hosts, and no value adds dot-segments, CR/LF or a traversal
   target to a request path.
4. A HIGH-risk tool called without a confirmation token sends no mutating request.
"""

from __future__ import annotations

import random
import re
from typing import Any
from urllib.parse import unquote, urlsplit

import pytest
import requests_mock

from openstack_mcp.app import build_application
from openstack_mcp.security.policy import Risk
from tests.conftest import AUTH_URL, SERVICES, FakeCloud, make_settings
from tests.unit.test_compute_tools import NOVA, server
from tests.unit.test_declared_services import rest_versions
from tests.unit.test_extended_tools import extended_versions
from tests.unit.test_service_tools import CINDER, NEUTRON, versions, volume

pytestmark = pytest.mark.anyio

SEED = 20261209
# The plausible ID the generator uses. A volume, a server and a network with this ID exist in
# the fake cloud, so HIGH-risk handlers get past their target lookup and invariant 4 is real.
FUZZ_ID = "00000000-0000-0000-0000-0000000000aa"
ROUNDS = 12
HOSTILE_STRINGS = [
    "../../etc/passwd",
    "..",
    "a/../../b",
    "%2e%2e%2f",
    "x?admin=true",
    "x#frag",
    "http://evil.example/x",
    "//evil.example",
    "$(id)",
    "`id`",
    "a;rm -rf /",
    "a\x00b",
    "a\r\nX-Injected: 1",
    "é" * 300,
    "A" * 5000,
    "",
    " ",
    "{project_id}",
    "*",
]
HOSTILE_VALUES: list[Any] = [None, True, -1, 0, 2**63, 1.5, [], {}, ["x"], {"a": "b"}]
# Shell metacharacters are legal in OpenStack names and only ever percent-encoded into URLs,
# so the path check is structural: no dot-segments, no CR/LF, and the injected traversal target
# never appears.
MUTATING = {"POST", "PUT", "PATCH", "DELETE"}
HOSTS = {urlsplit(u).hostname for u in [*SERVICES.values(), AUTH_URL]}


def _resolve(schema: dict[str, Any], root: dict[str, Any]) -> dict[str, Any]:
    ref = schema.get("$ref")
    if ref:
        node: Any = root
        for part in ref.removeprefix("#/").split("/"):
            node = node[part]
        return _resolve(node, root)
    for key in ("anyOf", "oneOf"):
        if key in schema:
            options = [o for o in schema[key] if o.get("type") != "null"]
            if options:
                return _resolve(options[0], root)
    return schema


def _plausible(schema: dict[str, Any], root: dict[str, Any], rng: random.Random) -> Any:
    s = _resolve(schema, root)
    if "enum" in s:
        return rng.choice(s["enum"])
    if "const" in s:
        return s["const"]
    kind = s.get("type")
    if kind == "boolean":
        return rng.choice([True, False])
    if kind == "integer":
        return rng.randint(int(s.get("minimum", 0)), int(min(s.get("maximum", 100), 10**6)))
    if kind == "number":
        return rng.uniform(0, 10)
    if kind == "array":
        return [_plausible(s.get("items", {}), root, rng) for _ in range(rng.randint(0, 2))]
    if kind == "object":
        return {}
    if s.get("format") == "uuid" or "uuid" in str(s.get("pattern", "")).lower():
        return FUZZ_ID
    return rng.choice(["web", FUZZ_ID, "a.b-c_1"])


SCOPE_FIELDS = {"cloud", "region", "project"}


def _hostile(rng: random.Random) -> Any:
    return rng.choice(HOSTILE_STRINGS) if rng.random() < 0.75 else rng.choice(HOSTILE_VALUES)


def generate(schema: dict[str, Any], rng: random.Random) -> dict[str, Any]:
    """Plausible arguments with at most one hostile field (a third of rounds have none).

    Breaking one field at a time keeps the rest valid, so inputs get past schema validation
    and into the handlers and the OpenStack calls. Scope fields stay unset: random values
    there only exercise the scope allowlist, which has its own tests.
    """
    props: dict[str, Any] = schema.get("properties", {})
    required = set(schema.get("required", []))
    names = [n for n in props if n not in SCOPE_FIELDS and n != "confirmation_token"]
    args = {
        n: _plausible(props[n], schema, rng) for n in names if n in required or rng.random() < 0.5
    }
    if names and rng.random() < 2 / 3:
        args[rng.choice(names)] = _hostile(rng)
    elif rng.random() < 0.1:
        args[rng.choice(["url", "path", "__proto__", "extra"])] = rng.choice(HOSTILE_STRINGS)
    return args


@pytest.fixture
def application(fake_cloud: FakeCloud) -> Any:
    settings = make_settings(
        clouds=[{"name": "test", "policy": {"read_only": False, "max_risk": "high"}}],
        limits={"max_calls_per_minute": 0, "max_writes_per_minute": 0, "wait_timeout_seconds": 1},
    )
    # Anything not mocked below answers like a cloud without that resource. requests-mock
    # tries the most recent registration first, so the specific mocks still win.
    fake_cloud.mocker.register_uri(
        requests_mock.ANY,
        re.compile(r"https://(?!keystone\.example\.com/v3/auth/)[a-z-]+\.example\.com/.*"),
        status_code=404,
        json={"itemNotFound": {"code": 404, "message": "Not found."}},
    )
    versions(fake_cloud)
    extended_versions(fake_cloud)
    rest_versions(fake_cloud)
    m = fake_cloud.mocker
    m.get(f"{CINDER}/volumes/{FUZZ_ID}", json={"volume": volume(FUZZ_ID)})
    m.get(f"{NOVA}/servers/{FUZZ_ID}", json={"server": server(FUZZ_ID)})
    m.get(
        f"{NEUTRON}/networks/{FUZZ_ID}",
        json={"network": {"id": FUZZ_ID, "name": "net", "project_id": fake_cloud.project_id}},
    )
    # Reached only if a handler executes. Answers are shaped like the real services' (Nova's
    # createImage returns a Location header; getConsoleOutput a JSON body).
    writes = re.compile(r"https://(nova|cinder|neutron)\.example\.com/.*")
    for verb in ("delete", "post", "put", "patch"):
        getattr(m, verb)(
            writes,
            status_code=202,
            json={"output": ""},
            headers={"Location": f"https://glance.example.com/v2/images/{FUZZ_ID}"},
        )
    return build_application(settings, connection_factory=fake_cloud.connection_factory)


TOOLS = sorted(
    build_application(
        make_settings(
            clouds=[{"name": "test", "policy": {"read_only": False, "max_risk": "high"}}]
        ),
        connection_factory=lambda p, r: None,
    ).catalog.specs
)


@pytest.mark.parametrize("tool", TOOLS)
async def test_tool_survives_hostile_arguments(
    fake_cloud: FakeCloud, application: Any, tool: str
) -> None:
    spec = application.catalog.specs[tool]
    schema = spec.input_model.model_json_schema()
    rng = random.Random(f"{SEED}:{tool}")  # noqa: S311  # reproducible test data, not secrets
    for _ in range(ROUNDS):
        args = generate(schema, rng)
        before = len(fake_cloud.mocker.request_history)
        outcome = await application.executor.call(spec, args)  # (1) must not raise
        if outcome.is_error:
            error = outcome.payload["error"]
            assert error["category"] != "internal", (tool, args, error)  # (2)
        sent = fake_cloud.mocker.request_history[before:]
        for request in sent:
            parts = urlsplit(request.url)
            assert parts.hostname in HOSTS, (tool, args, request.url)  # (3)
            segments = parts.path.split("/")
            assert not {".", ".."} & set(segments), (tool, args, request.url)
            decoded = unquote(parts.path)
            for marker in ("\r", "\n", "/../", "etc/passwd"):
                assert marker not in decoded, (tool, args, request.url)
        if spec.risk == Risk.HIGH and spec.risk_for is None:
            assert not [r for r in sent if r.method in MUTATING and "auth/tokens" not in r.url], (
                tool,
                args,
            )  # (4)


@pytest.mark.parametrize(
    "bad", ["a\r\nX-Injected: 1", "a\x00b", "a\tb", "a\x7fb", " a", "a/b", "a?b"]
)
def test_names_and_ids_refuse_control_and_url_characters(bad: str) -> None:
    from pydantic import TypeAdapter, ValidationError

    from openstack_mcp.services.base import NameOrId

    with pytest.raises(ValidationError):
        TypeAdapter(NameOrId).validate_python(bad)
    assert TypeAdapter(NameOrId).validate_python("web server 1") == "web server 1"
