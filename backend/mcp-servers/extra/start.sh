#!/usr/bin/env bash
# 공개 MCP 묶음을 127.0.0.1:9100 에 띄운다 (컨테이너에서는 EXTRA_MCP_HOST·EXTRA_MCP_ALLOWED_HOST 로 다른 컨테이너의 요청을 받는다. compose.yaml).
# - 버전을 고정한다 (켤 때마다 최신판을 받아 돌리지 않게). 올릴 때는 바뀐 내용을 확인하고 여기 숫자만 바꾼다.
# - 자식 서버에 이 셸의 환경변수(키 포함)를 넘기지 않는다 (--no-pass-environment).
# - 직원끼리 저장소를 같이 쓰는 memory 서버는 넣지 않는다. 기억은 플랫폼의 사용자 기억을 쓴다.
# - excel 은 EXCEL_MCP_DIR(환경변수, 없으면 루트 .env) 폴더만 쓴다. 직원별 하위 폴더 고정은 플랫폼이 한다
#   (config/tools.yaml 의 user_folders). 백엔드도 같은 폴더를 읽어 만든 파일을 내 문서에 저장한다.
# - URL 을 받는 도구(fetch·screenshot)는 플랫폼 gateway 의 URL 검사(middleware.yaml always.url_guard)를 지난다.
set -euo pipefail

cd "$(dirname "$0")/../../.."
excel_dir="${EXCEL_MCP_DIR:-$(sed -n 's/^EXCEL_MCP_DIR=//p' .env 2>/dev/null | tail -1)}"
if [ -z "$excel_dir" ]; then
  echo "EXCEL_MCP_DIR 이 비어 있어요 (루트 .env 에 적어 주세요)." >&2
  exit 1
fi
mkdir -p "$excel_dir"
npx_bin=npx
if command -v cygpath >/dev/null 2>&1; then
  npx_bin=npx.cmd
fi

exec uvx mcp-proxy@0.15.2 --port 9100 --host "${EXTRA_MCP_HOST:-127.0.0.1}" ${EXTRA_MCP_ALLOWED_HOST:+--allowed-host "$EXTRA_MCP_ALLOWED_HOST"} --transport streamablehttp --no-pass-environment \
  --named-server fetch 'uvx mcp-server-fetch@2026.12.11' \
  --named-server bizdays "$npx_bin -y @qinisolabs/bizdays@0.2.2" \
  --named-server mermaid "$npx_bin -y mcp-mermaid@0.4.1" \
  --named-server screenshot "$npx_bin -y openscreenshot@2.5.2" \
  --named-server excel "uvx excel-mcp-server@2.5.4 stdio --allow-dir $excel_dir"
