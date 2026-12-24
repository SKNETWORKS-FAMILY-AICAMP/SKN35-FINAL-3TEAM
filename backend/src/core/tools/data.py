"""데이터 묶음 계약 (조회 → 가공 → 산출 사이에 오가는 공통 형식).

조회 도구(어느 업무든)가 결과를 이 형식으로 돌려주면, 업무를 모르는 공통 모듈이 그대로 이어 쓴다.
- 가공: 계산(calculate)·답 쓰기가 items·tables 의 숫자만 근거로 쓴다 (숫자 대조 검사).
- 산출: 문서 양식(업종 프로필의 document_forms)이 bundle_id 로 묶음을 받아 칸을 채운다. 숫자는 모델이 넘기지 않는다.
- 보관: 플랫폼이 성공한 조회 결과 중 이 형식인 것을 요청자 소유로 보관하고 bundle_id 를 붙인다.
  산출 도구는 bundle_id 로 다시 읽고 소유자를 확인한다 (모델이 숫자를 바꿔 넘길 수 없다).

예 (금리·환율):
  {"kind": "data_bundle", "domain": "market", "source": "한국은행 ECOS (사내 시장 DB)", "as_of": "2026-12-09",
   "items": [{"key": "USD", "label": "미국 달러", "value": 1470.5, "unit": "원", "as_of": "2026-12-09",
              "previous": 1467.3, "change": 3.2, "change_pct": 0.22}],
   "tables": {}, "notes": ["요청일 값이 없어 12-08 값을 사용했습니다."]}

구현 없이 타입만 둔다. 검사·보관 구현: app/services/bundles.py
"""

from __future__ import annotations

from typing import Any, Literal, Protocol, TypedDict

BUNDLE_KIND = "data_bundle"


class DataItem(TypedDict, total=False):
    key: str          # 업무 안에서 고유한 이름 (예: USD, BASE_RATE, 만기경과)
    label: str        # 사람이 읽는 이름
    value: Any        # 숫자 또는 글 (없으면 None)
    unit: str         # 원, %, 건 ...
    as_of: str        # 이 값의 실제 기준일 (YYYY-MM-DD)
    previous: Any     # 직전 값 (비교할 때)
    previous_as_of: str
    change: Any       # 직전 대비 증감 (코드가 계산)
    change_pct: Any   # 직전 대비 증감률 % (코드가 계산)
    period_first: Any        # 기간 조회: 기간 첫 관측값 (직전 값이 아니다)
    period_first_as_of: str
    period_change: Any       # 기간 첫 관측 대비 증감 (코드가 계산)
    period_change_pct: Any
    level_note: str   # 기간 조회: 물어본 기준값을 넘거나 내려간 날
    note: str
    since: str        # 같은 값이 처음 관측된 날 (값이 오래 그대로일 때)
    status: str       # 요청 기준일 대비 확인 상태 (예: 요청일과 관측일 다름, 값 없음)


class DataBundle(TypedDict, total=False):
    kind: Literal["data_bundle"]
    bundle_id: str                      # 플랫폼이 보관하면서 붙인다
    domain: str                         # 업무 이름 (예: market)
    source: str                         # 출처 (사람이 읽는 이름)
    source_tool: str                    # 이 묶음을 만든 조회 도구 (플랫폼이 붙인다)
    as_of: str                          # 대표 기준일
    period: dict[str, str]              # 기간 조회면 {"start": ..., "end": ...}
    items: list[DataItem]               # 핵심 값
    tables: dict[str, list[dict[str, Any]]]  # 이름 → 행 목록 (양식의 표 칸이 from 으로 가리킨다)
    notes: list[str]                    # 주의 사항 (값이 없음, 기준일이 다름 등)


class BundleStore(Protocol):
    """데이터 묶음 보관소. 요청자(owner) 것만 돌려준다."""

    async def put_bundle(self, owner_id: str, bundle: DataBundle) -> str: ...

    async def get_bundle(self, owner_id: str, bundle_id: str) -> DataBundle | None: ...
