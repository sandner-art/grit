#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-or-later
# Build + validate the extension zip from this repository.
# usage: tools/build.sh [path/to/blender]      -> dist/grit-<version>.zip
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
BL="${1:-${BLENDER:-blender}}"
V_INIT="$(python3 -c "import re,sys; print('.'.join(re.search(r'^VERSION\s*=\s*\((\d+),\s*(\d+),\s*(\d+)\)', open(sys.argv[1]).read(), re.M).groups()))" "$ROOT/__init__.py")"
V_MANIFEST="$(python3 -c "import re,sys; print(re.search(r'^version\s*=\s*\"([^\"]+)\"', open(sys.argv[1]).read(), re.M).group(1))" "$ROOT/blender_manifest.toml")"
if [ "$V_INIT" != "$V_MANIFEST" ]; then
  echo "version mismatch: __init__.py $V_INIT vs blender_manifest.toml $V_MANIFEST" >&2; exit 1
fi
mkdir -p "$ROOT/dist"
"$BL" --command extension build --source-dir "$ROOT" --output-dir "$ROOT/dist"
"$BL" --command extension validate "$ROOT/dist/grit-$V_MANIFEST.zip"
