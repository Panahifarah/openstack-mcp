"""Rebuild scripts/openapi/index.json from the pinned codegenerator spec archive (ADR-007).

The specs are about 17 MB of YAML, so the repository keeps only this derived index: per service
and major version, every operation's method, path (relative to the version root), operation ID,
microversion range, deprecation flag and query parameter names.

Usage (needs network; run when re-pinning, not in CI):

    uv run python scripts/openapi/build_index.py [--archive PATH]

Without --archive the archive named in pin.json is downloaded to a temporary directory. Either
way its SHA-256 must match pin.json, so the index always corresponds to the pinned revision.
Zuul keeps build artifacts for a limited time; to re-pin, point pin.json at a newer successful
build of codegenerator-tox-publish-openapi-specs and update archive_sha256.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
import tarfile
import tempfile
import urllib.request
from pathlib import Path
from typing import Any

import yaml

HERE = Path(__file__).resolve().parent
PIN = HERE / "pin.json"
INDEX = HERE / "index.json"
# ./specs/<service-type>/v<major>.yaml: the unsuffixed file per major version.
MEMBER = re.compile(r"^\./specs/(?P<service>[a-z][a-z-]*)/v(?P<major>\d+)\.yaml$")
VERSION_ROOT = re.compile(r"^/v\d+(?:\.\d+)?(?=/|$)")
METHODS = ("get", "put", "post", "delete", "patch", "head")


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _resolve(spec: dict[str, Any], param: dict[str, Any]) -> dict[str, Any]:
    ref = param.get("$ref")
    if not ref:
        return param
    node: Any = spec
    for part in ref.removeprefix("#/").split("/"):
        node = node[part]
    return dict(node)


def _operations(spec: dict[str, Any]) -> list[dict[str, Any]]:
    ops = []
    for raw_path, item in sorted(spec.get("paths", {}).items()):
        path = VERSION_ROOT.sub("", raw_path) or "/"
        shared = [_resolve(spec, p) for p in item.get("parameters", [])]
        for method in METHODS:
            op = item.get(method)
            if not isinstance(op, dict):
                continue
            params = shared + [_resolve(spec, p) for p in op.get("parameters", [])]
            ext = op.get("x-openstack") or {}
            ops.append(
                {
                    "method": method.upper(),
                    "path": path,
                    "operation_id": op.get("operationId"),
                    "min_version": ext.get("min-ver"),
                    "max_version": ext.get("max-ver"),
                    "deprecated": bool(op.get("deprecated", False)),
                    "query": sorted({p["name"] for p in params if p.get("in") == "query"}),
                }
            )
    return ops


def build(archive: Path) -> dict[str, Any]:
    pin = json.loads(PIN.read_text())
    actual = _sha256(archive)
    if actual != pin["archive_sha256"]:
        sys.exit(f"archive sha256 {actual} does not match pin.json")
    services: dict[str, Any] = {}
    with tarfile.open(archive, "r:gz") as tar:
        for member in tar.getmembers():
            match = MEMBER.match(member.name)
            if not match or not member.isfile():  # no links, devices or other paths
                continue
            fh = tar.extractfile(member)
            if fh is None:
                continue
            spec = yaml.safe_load(fh)
            info = spec.get("info", {})
            services.setdefault(match["service"], {})[match["major"]] = {
                "title": info.get("title"),
                "max_microversion": str(info.get("version")),
                "operations": _operations(spec),
            }
    return {"pin": pin, "services": dict(sorted(services.items()))}


def main() -> None:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("--archive", type=Path, help="local copy of the pinned archive")
    args = parser.parse_args()
    if args.archive:
        index = build(args.archive)
    else:
        url = json.loads(PIN.read_text())["archive_url"]
        if not url.startswith("https://"):
            sys.exit("archive_url must be https")
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "docs.tar.gz"
            urllib.request.urlretrieve(url, target)  # noqa: S310  # https only, checked above
            index = build(target)
    INDEX.write_text(json.dumps(index, indent=1, sort_keys=True) + "\n")
    total = sum(len(v["operations"]) for s in index["services"].values() for v in s.values())
    print(
        f"{len(index['services'])} services, {total} operations -> {INDEX.relative_to(Path.cwd())}"
    )


if __name__ == "__main__":
    main()
