# 공개 MCP 묶음을 127.0.0.1:9100 에 띄운다. 규칙은 start.sh 의 설명과 같다
# (버전 고정 · 환경변수 넘기지 않음 · 공용 저장소 서버 제외 · URL 도구는 gateway 의 URL 검사).
$ErrorActionPreference = 'Stop'
Get-Command uvx, npx.cmd -ErrorAction Stop | Out-Null

Push-Location (Resolve-Path (Join-Path $PSScriptRoot '../../..')).Path
try {
    $excelDir = $env:EXCEL_MCP_DIR
    if (-not $excelDir -and (Test-Path .env)) {
        $excelDir = (Select-String -Path .env -Pattern '^EXCEL_MCP_DIR=(.*)$' | Select-Object -Last 1).Matches.Groups[1].Value
    }
    if (-not $excelDir) { throw 'EXCEL_MCP_DIR 이 비어 있어요 (루트 .env 에 적어 주세요).' }
    New-Item -ItemType Directory -Force -Path $excelDir | Out-Null
    uvx mcp-proxy@0.15.2 --port 9100 --host 127.0.0.1 --transport streamablehttp --no-pass-environment `
        --named-server fetch 'uvx mcp-server-fetch@2026.12.11' `
        --named-server bizdays 'npx.cmd -y @qinisolabs/bizdays@0.2.2' `
        --named-server mermaid 'npx.cmd -y mcp-mermaid@0.4.1' `
        --named-server screenshot 'npx.cmd -y openscreenshot@2.5.2' `
        --named-server excel "uvx excel-mcp-server@2.5.4 stdio --allow-dir $excelDir"
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
} finally {
    Pop-Location
}
