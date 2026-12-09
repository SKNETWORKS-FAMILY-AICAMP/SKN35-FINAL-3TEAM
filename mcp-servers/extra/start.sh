#!/usr/bin/env bash
# 외부 MCP 6개(fetch, memory, excel, bizdays, mermaid, screenshot)를 HTTP 포트 하나(9100)로 띄운다.
# 백엔드는 .env 의 EXTRA_MCP_URLS 로 http://127.0.0.1:9100/servers/<이름>/mcp 에 붙는다.
# 필요: uv(uvx), Node.js(npx). 백엔드보다 먼저 켠다. 데이터는 저장소의 data/extra_mcp 에 쌓인다(커밋 안 됨).
# 회사망 등에서 인증서 오류가 나면 SSL_CERT_FILE, NODE_EXTRA_CA_CERTS 를 미리 export 하고 실행한다(그대로 넘겨준다).
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
# Windows(Git Bash)에서는 /c/... 경로를 C:/... 로 바꿔야 uvx·npx 하위 프로세스가 읽는다
command -v cygpath >/dev/null 2>&1 && ROOT="$(cygpath -m "$ROOT")"
DATA="$ROOT/data/extra_mcp"
mkdir -p "$DATA/excel"
export MEMORY_FILE_PATH="$DATA/memory.jsonl"
# Windows(Git Bash)에서는 npx 대신 npx.cmd 를 써야 하위 프로세스로 실행된다
NPX=npx; command -v npx.cmd >/dev/null 2>&1 && NPX=npx.cmd
exec uvx mcp-proxy --port 9100 --host 127.0.0.1 --transport streamablehttp --pass-environment \
  --named-server fetch 'uvx mcp-server-fetch' \
  --named-server memory "$NPX -y @modelcontextprotocol/server-memory" \
  --named-server excel "uvx excel-mcp-server stdio --allow-dir $DATA/excel" \
  --named-server bizdays "$NPX -y @qinisolabs/bizdays" \
  --named-server mermaid "$NPX -y mcp-mermaid" \
  --named-server screenshot "$NPX -y openscreenshot"
