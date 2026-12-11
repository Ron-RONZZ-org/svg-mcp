#!/usr/bin/env bash
# Copy the owner's chart-ir contract into svg-mcp's pinned copy.
# Usage: tools/sync-chart-ir.sh /path/to/ronzz-pdf-figures-mcp
set -euo pipefail
owner="${1:?path to ronzz-pdf-figures-mcp checkout}"
here="$(cd "$(dirname "$0")/.." && pwd)"
for name in chart-ir.schema.json chart-ir.example.json; do
  cp "$owner/contract/$name" "$here/src/svg_mcp/contract/$name"
done
echo "pinned chart-ir from $owner"
