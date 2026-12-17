#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "$0")/../../.."
data="$PWD/data/extra_mcp"
npx_bin=npx
if command -v cygpath >/dev/null 2>&1; then
  data="$(cygpath -m "$data")"
  npx_bin=npx.cmd
fi
mkdir -p data/extra_mcp/excel
export MEMORY_FILE_PATH="$data/memory.jsonl"

exec uvx mcp-proxy --port 9100 --host 127.0.0.1 --transport streamablehttp --pass-environment \
  --named-server fetch 'uvx mcp-server-fetch' \
  --named-server memory "$npx_bin -y @modelcontextprotocol/server-memory" \
  --named-server excel 'uvx excel-mcp-server stdio --allow-dir data/extra_mcp/excel' \
  --named-server bizdays "$npx_bin -y @qinisolabs/bizdays" \
  --named-server mermaid "$npx_bin -y mcp-mermaid" \
  --named-server screenshot "$npx_bin -y openscreenshot"
