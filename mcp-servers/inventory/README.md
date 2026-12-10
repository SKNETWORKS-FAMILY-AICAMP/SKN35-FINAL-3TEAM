# inventory MCP (시연용 가상 제조 재고)

플랫폼의 조회 → 가공 → 산출 모듈을 **은행이 아닌 업무에 하네스 코드 수정 없이 붙일 수 있는지** 보이려고 만든 서버다.
결과는 플랫폼 공통 데이터 묶음(`contracts/data.py`) 형식으로 돌려준다.

실행 (기본 `127.0.0.1:9200/mcp`):

```bash
PYTHONPATH=mcp-servers/inventory/src uv run --no-sync python -m inventory_mcp.server
```

플랫폼에 붙이기 (`.env`):

```
EXTRA_MCP_URLS=...,inventory=http://127.0.0.1:9200/mcp
```

붙일 때 더한 것 (코드 아님): `config/domains/inventory.yaml`, `config/document_forms/stock-daily-brief.json`,
`config/agent_templates.yaml` 의 `mfg-inventory`, `config/permissions.yaml` 의 재고 조회 규칙.
