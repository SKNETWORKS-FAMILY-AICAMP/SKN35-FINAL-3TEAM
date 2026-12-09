# 외부 MCP 6개를 HTTP 포트 하나(9100)로 띄운다. (start.sh 와 같은 내용의 PowerShell 판)
# 필요: uv(uvx), Node.js(npx). 백엔드보다 먼저 켠다. 데이터는 data/extra_mcp 에 쌓인다(커밋 안 됨).
# 인증서 오류가 나면 $env:SSL_CERT_FILE, $env:NODE_EXTRA_CA_CERTS 를 먼저 설정하고 실행한다.
$Root = (Resolve-Path "$PSScriptRoot\..\..").Path -replace '\', '/'
$Data = "$Root/data/extra_mcp"
New-Item -ItemType Directory -Force "$Data/excel" | Out-Null
$env:MEMORY_FILE_PATH = "$Data/memory.jsonl"
uvx mcp-proxy --port 9100 --host 127.0.0.1 --transport streamablehttp --pass-environment `
  --named-server fetch 'uvx mcp-server-fetch' `
  --named-server memory 'npx.cmd -y @modelcontextprotocol/server-memory' `
  --named-server excel "uvx excel-mcp-server stdio --allow-dir $Data/excel" `
  --named-server bizdays 'npx.cmd -y @qinisolabs/bizdays' `
  --named-server mermaid 'npx.cmd -y mcp-mermaid' `
  --named-server screenshot 'npx.cmd -y openscreenshot'
