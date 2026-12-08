# 시장 데이터 MCP · UC-02 금리·환율

흐름은 하나다.

1. **관리자 쪽(아침 수집)**: 평일 09:10 예약 작업이 이 MCP 의 `collect_market_data` 를 불러
   한국은행 ECOS 에서 USD·JPY(100엔)·EUR·CNY 환율과 기준금리를 받아 **시장 DB** 에 넣는다.
   서버가 09:10 뒤에 켜지면 그날 수집은 켜질 때 한 번 보충한다. 관리자는 '시장 데이터' 화면에서 지금 수집할 수 있다.
2. **검사**: 직전 관측값보다 환율이 3% 넘게, 기준금리가 0.5%p 넘게 움직이면 바로 쓰지 않고 보류(`held`)한다.
   관리자가 '시장 데이터' 화면에서 승인(그 값을 씀) 또는 버리기(쓰지 않음)를 고른다. 둘 다 기록이 남는다.
3. **직원**: 시장 DB 의 확인된 값만 쓴다.
   - '금리·환율' 화면: 기간을 골라 날짜별 표·추이를 보고 CSV 로 받는다.
   - 채팅: "2026-12-08 금리·환율 리포트 만들어줘" → 양식 검색·읽기 → 시장 DB 조회 → 요약 → 저장. 저장한 리포트는 **내 문서**(만든 사람만)에서 PDF·DOCX 로 받는다.

에이전트가 URL·인증키·통계 코드를 만들거나 입력하지 않는다. ECOS 인증키는 이 MCP 프로세스에만 둔다.

## 도구

| 도구 | 쓰는 곳 | 역할 |
|---|---|---|
| `market_snapshot` | 채팅 (에이전트 도구) | 기준일의 환율·기준금리. 실제 관측일·직전 값 대비를 코드로 계산 |
| `market_history` | 직원 '금리·환율' 화면 (`GET /api/market/history`) | 기간(최대 400일)의 날짜별 값 |
| `collect_market_data` | 예약 작업 `market_collect`, 관리자 '지금 수집' | ECOS 에서 받아 시장 DB 에 적재 |
| `market_fetches` | 관리자 '시장 데이터' 화면 | 최근 수집 기록 (성공·오류, 계열별 새 값·정정·보류 수) |
| `market_held_values` | 관리자 '시장 데이터' 화면 | 보류 값과 그날 쓰는 값·직전 값 |
| `review_market_value` | 관리자 '시장 데이터' 화면 | 보류 값 승인(`approve`)·버리기(`discard`) |

관리자 도구는 플랫폼이 관리자인지 확인한 뒤에만 부른다 (`apps/api/src/routers/market.py`). 에이전트 도구 목록에는 `market_snapshot` 만 들어간다.
양식 검색·읽기(`search_report_templates`, `get_report_template`)와 저장(`save_morning_report`)은 플랫폼 안에서 돈다
(`apps/api/src/tools/market.py`, 작성 코드는 이 패키지의 `MarketService`·`report_templates.py`·`report_documents.py`).

플랫폼이 로그인 사용자 ID 를 `requester_id` 로 넣는다. 모델 입력에는 없다. 다른 사용자의 조회 결과로 저장할 수 없다.

## 시장 DB

마이그레이션 0014: `market_fetch`(수집 기록), `market_value`(값, 상태 `accepted`·`held`·`superseded`).

- 받은 기록은 성공·빈 응답·오류 모두 `market_fetch` 에 남는다.
- 같은 날짜에 다른 값이 오면 이전 값은 지우지 않고 정정 표시(`superseded`)만 하고 새 값을 쓴다. 같은 값은 다시 넣지 않는다.
- 보류 값 승인: 그날 쓰던 값이 있으면 정정 표시하고 보류 값을 `accepted` 로. 버리기: 보류 값을 `superseded` 로 (메모에 관리자 ID).
- 직원 조회·리포트는 `accepted` 값만 읽는다.

## 실행 · 저장소 최상위

`mcp-servers/market/.env.example` 을 `.env` 로 복사하고 `DATABASE_URL`(플랫폼과 같은 DB, **필수**)과 `ECOS_API_KEY` 를 넣는다.

```cmd
uv run --no-sync --env-file mcp-servers/market/.env --package market-mcp market-mcp
```

`http://127.0.0.1:8002/health` 에 `"mode": "db"`, `"collect": true` 가 보이면 시작된 것이다.
플랫폼 `.env` 에 `SCHEDULER_ENABLED=true` 를 두면 평일 09:10 에 자동 수집한다.

손으로 한 번 수집하려면 (예약 작업과 같은 일):

```cmd
uv run --no-sync --env-file mcp-servers/market/.env --package market-mcp market-collect --days 10
```

인증키 없이 시연·시험하려면 `MARKET_COLLECT_MODE=replay` 로 함께 제공한 기록 파일을 시장 DB 에 넣을 수 있다.
이 값은 실시간이 아니며, 조회·리포트에 "시연용 기록 파일로 넣은 값" 안내가 붙는다. ECOS 실패 시 자동으로 바꾸지 않는다.

## ECOS

공식 안내: https://ecos.bok.or.kr/api/ . 키가 없거나 ECOS 가 거부하면 그 계열은 오류로 기록한다.
키가 포함된 URL·예외 원문은 응답·일반 로그에 남기지 않는다. 고정된 `ecos.bok.or.kr` HTTPS 경로만 요청하고 리디렉션은 따르지 않는다.

| 계열 | 통계표 | 항목 | 단위 |
|---|---|---|---|
| USD | 731Y001 | 0000001 | 원/1달러 |
| JPY | 731Y001 | 0000002 | 원/100엔 |
| EUR | 731Y001 | 0000003 | 원/1유로 |
| CNY | 731Y001 | 0000053 | 원/1위안 |
| 기준금리 | 722Y001 | 0101000 | 연 % |

ECOS 의 제공·갱신 시각은 확인하지 않았다(미확인). 해당 날짜에 값이 없으면 과거 값과 실제 날짜를 표시한다.

## 설정

- 플랫폼 `.env`: `MARKET_MCP_URL`(기본 `http://127.0.0.1:8002/mcp`, 비우면 시장 도구·화면 끔), `MARKET_MCP_TOKEN`, `SCHEDULER_ENABLED`.
- MCP `.env`: `DATABASE_URL`(필수), `ECOS_API_KEY`, `MARKET_COLLECT_MODE`(`live` 기본 / `replay`), `MARKET_REPLAY_FILE`,
  `MARKET_MCP_HOST`·`MARKET_MCP_PORT`, `MARKET_MCP_TOKEN`(플랫폼과 같은 값).
- 양식: `REPORT_TEMPLATES_DIR`(기본 `config/report_templates`), `REPORT_DEFAULT_TEMPLATE`(기본 `market-daily`).
- 리포트 저장 위치: 플랫폼 문서 저장소 (`DOC_STORE`). MCP 는 리포트를 저장하지 않는다.

## 보호·검증

- 기준일 생략 시 한국 시간 오늘. 미래·잘못된 날짜는 거절. 날짜를 추측하지 않고 물어본다.
- 조회 범위는 기준일 이전 400일. 값이 없는 계열은 '값 없음', 시장 DB 조회 자체가 실패하면 오류.
- Decimal 로 증감·증감률 계산, JPY 를 다시 100배 하지 않음.
- 저장은 본인 소유의 고정된 조회 결과로만. 모델이 쓴 표·수치를 받지 않는다.
- 요약 숫자가 확인한 값·날짜에 없거나 투자 권유 등 금지 표현이면 요약을 빼고 표·출처만 저장한다 (숫자 집합 검사, 의미 검증은 아님).
- 읽기·저장은 기존 권한/감사 경로를 거친다. 연결 장애 뒤 저장을 자동 재시도하지 않는다.

## 아직 안 한 것

- 실제 운영 시 데이터 최신성 기준, 하루 두 번 수집 여부(16시 등) 결정.
- 회사 양식 RAG 검색, 원본 HWPX/DOCX 서식 유지 출력.
- 배포(`compose.yaml`)의 `SCHEDULER_ENABLED`·ECOS 키 설정은 배포 담당 확인 필요.

## 회사 양식으로 교체하기

양식은 `config/report_templates` 의 JSON 이다 (`sections` 로 제목·문단·필드·표 배치). 고치면 다음 검색부터 반영되고,
기존 리포트는 당시 양식 버전과 본문을 보관하므로 바뀌지 않는다. 자세한 내용은 `config/report_templates/README.md`.

## 테스트

```cmd
uv run --no-sync pytest -q tests/test_market_collect.py tests/test_market_tools.py tests/test_report_templates.py tests/test_scheduler.py
```

실제 ECOS 대신 모의 응답과 기록 파일을 메모리 시장 DB 에 적재해 쓴다. `tests/db/test_db_market.py` 는 실제 DB 가 있을 때만 돈다.
