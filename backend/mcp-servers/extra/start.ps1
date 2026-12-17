# Start the configured extra MCP servers on the local machine.
$ErrorActionPreference = 'Stop'
Get-Command uvx, npx.cmd -ErrorAction Stop | Out-Null

Push-Location (Resolve-Path (Join-Path $PSScriptRoot '../../..')).Path
try {
    New-Item -ItemType Directory -Force 'data/extra_mcp/excel' | Out-Null
    $env:MEMORY_FILE_PATH = (Join-Path (Get-Location).Path 'data/extra_mcp/memory.jsonl')
    uvx mcp-proxy --port 9100 --host 127.0.0.1 --transport streamablehttp --pass-environment `
        --named-server fetch 'uvx mcp-server-fetch' `
        --named-server memory 'npx.cmd -y @modelcontextprotocol/server-memory' `
        --named-server excel 'uvx excel-mcp-server stdio --allow-dir data/extra_mcp/excel' `
        --named-server bizdays 'npx.cmd -y @qinisolabs/bizdays' `
        --named-server mermaid 'npx.cmd -y mcp-mermaid' `
        --named-server screenshot 'npx.cmd -y openscreenshot'
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
} finally {
    Pop-Location
}
