#!/usr/bin/env bash
# Build the Claude Desktop bundle (dist/openstack-mcp-<version>.mcpb) from tracked files only.
#
# The bundle uses the MCPB "uv" server type: it carries pyproject.toml, uv.lock and the package
# source, and the host installs the locked dependencies with uv. No virtual environment or
# compiled code is bundled. Requires uv and Node.js (npx runs the pinned official mcpb CLI).
#
# Usage: scripts/release/build_mcpb.sh
set -euo pipefail

MCPB_CLI="@anthropic-ai/mcpb@2.1.2"

root="$(git -C "$(dirname "$0")" rev-parse --show-toplevel)"
cd "$root"

stage="$(mktemp -d)"
trap 'command rm -rf "$stage"' EXIT

# Tracked files only: nothing ignored or local (venvs, caches, clouds.yaml) can slip in.
git ls-files -z -- pyproject.toml uv.lock README.md LICENSE src \
  | xargs -0 -I{} install -D -m 0644 {} "$stage/{}"
install -m 0644 mcpb/manifest.json "$stage/manifest.json"

version="$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["version"])' "$stage/manifest.json")"
mkdir -p dist
out="dist/openstack-mcp-${version}.mcpb"

npx --yes "$MCPB_CLI" validate "$stage/manifest.json"
npx --yes "$MCPB_CLI" pack "$stage" "$out"
echo "built $out"
