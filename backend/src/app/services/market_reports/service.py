"""Build and store reports from market snapshots already fetched by MCP."""

from __future__ import annotations

import asyncio
import os
import re
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from uuid import uuid4

from .errors import MarketError
from .report_templates import ReportTemplateCatalog
from .report_documents import fill_document, report_values, document_text

FORBIDDEN = ("전망", "예상", "것으로 보", "때문", "우려", "기대", "추천", "매수", "매도")


def check_summary(summary: str, snapshot: dict) -> dict:
    allowed = {Decimal(100), Decimal(1)}  # 표의 100엔·1달러/1유로/1위안 단위
    signed = set(allowed)
    dates = [snapshot["base_date"]]
    for row in snapshot["fx"] + snapshot["rates"]:
        for key in ("value", "prev_value", "change", "change_pct"):
            if row.get(key) is not None:
                value = Decimal(str(row[key]))
                allowed.add(abs(value))
                signed.add(value)
        dates += [row[k] for k in ("actual_date", "prev_date", "observed_since") if row.get(k)]
    for value in dates:
        allowed.update(Decimal(part) for part in value.split("-"))
        signed.update(Decimal(part) for part in value.split("-"))
    actual_count = sum(not row.get("missing") for row in snapshot["fx"])
    wrong_counts = []
    def check_currency_count(match):
        raw = match[1]
        if int(raw) != actual_count:
            wrong_counts.append(raw)
        return match[0].replace(raw, "", 1)
    numeric_summary = re.sub(r"(\d+)\s*(?:개|종)(?:의)?\s*(?:주요\s*)?통화", check_currency_count, summary)
    bad = wrong_counts + [token for token in re.findall(r"(?<!\d)[+-]?\d[\d,]*(?:\.\d+)?", numeric_summary)
           if not any(abs(Decimal(token.replace(',', '')) - value) < Decimal('.005')
                      for value in (signed if token.startswith(('+', '-')) else allowed))]
    forbidden = [word for word in FORBIDDEN if word in summary]
    if "{{" in summary or "}}" in summary:
        forbidden.append("요약에 미작성 입력 위치가 남음")
    if any(row.get("stale") for row in snapshot["fx"] + snapshot["rates"]) and re.search(r"이후[^.!?\n]*변동[^.!?\n]*(?:없|않)", summary):
        forbidden.append("관측되지 않은 기간의 변동 여부 단정")
    sentences = [s for s in re.split(r"(?<=[.!?])\s+|\n+", summary.strip()) if s.strip()]
    return {"passed": bool(summary.strip()) and not bad and not forbidden and len(sentences) <= 3,
            "numbers_not_in_table": bad, "forbidden_words": forbidden, "sentences": len(sentences)}


class MarketService:
    def __init__(self, store, templates_dir: Path | None = None) -> None:
        self.store = store
        self.templates = ReportTemplateCatalog(templates_dir or Path(os.environ.get("REPORT_TEMPLATES_DIR", "config/report_templates")))
        self.default_template = os.environ.get("REPORT_DEFAULT_TEMPLATE", "market-daily")

    async def search_report_templates(self, requester_id: str, query: str = "") -> dict:
        self._owner(requester_id)
        matches = await asyncio.to_thread(self.templates.search, query)
        lines = ["## 사용 가능한 보고서 양식", "테스트용 예시 양식이며 실제 은행 공식 서식이 아닙니다."]
        lines += [f"- **{m['name']}** · 버전 {m['version']} — {m['description']}" for m in matches]
        if not matches:
            lines += ["요청에 맞는 양식을 찾지 못했습니다."]
        return {"matches": matches, "search_backend": "local_keywords", "markdown": "\n\n".join(lines)}

    async def get_report_template(self, requester_id: str, template_id: str, expected_hash: str | None = None) -> dict:
        self._owner(requester_id)
        template = await asyncio.to_thread(self.templates.get, template_id, expected_hash)
        selection = {"id": uuid4().hex, "owner_user_id": requester_id, "template": template}
        await self._write("template_selections", selection)
        return {"template_selection_id": selection["id"], "template": template,
                "markdown": f"## {template['name']} · 버전 {template['version']}\n\n{template['description']}\n\n" +
                "\n".join(s.get("text", "") or s.get("label", "") or s.get("binding", "") for s in template["sections"])}

    def _owner(self, owner: str) -> str:
        if not isinstance(owner, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", owner):
            raise MarketError("로그인 사용자 정보를 확인할 수 없습니다.")
        return owner

    async def _write(self, kind: str, payload: dict) -> None:
        """플랫폼 문서 저장소(async)에 쓴다."""
        await self.store.write(kind, payload)

    async def _read(self, kind: str, ident: str, owner: str) -> dict:
        self._owner(owner)
        if not isinstance(ident, str) or not re.fullmatch(r"[0-9a-f]{32}", ident):
            raise MarketError("열람 가능한 시장 자료를 찾을 수 없습니다.")
        return await self.store.read(kind, ident, owner)

    async def save_morning_report(self, requester_id: str, snapshot_id: str, summary: str = "",
                                  template_selection_id: str | None = None) -> dict:
        if not isinstance(summary, str) or len(summary) > 2000:
            raise MarketError("요약은 2,000자 이내의 문자열이어야 합니다.")
        snapshot = await self._read("snapshots", snapshot_id, requester_id)
        if template_selection_id:
            selection = await self._read("template_selections", template_selection_id, requester_id)
            template = selection["template"]
            # 내용은 읽은 버전으로 고정하되, 관리자가 사용 중단/삭제한 양식으로 새 보고서를 만들지는 않는다.
            await asyncio.to_thread(self.templates.get, template["id"])
        else:
            template = await asyncio.to_thread(self.templates.get, self.default_template)
        # 간단 환율 양식처럼 금리를 사용하지 않는 양식에서는 요약에도 그 자료를 넣지 않는다.
        scoped = snapshot
        if "rates" not in template["bindings"] and "data_quality" not in template["bindings"]:
            scoped = {**snapshot, "rates": [], "warnings": [w for w in snapshot["warnings"] if not w.startswith("기준금리:")]}
        check = check_summary(summary, scoped)
        report = {"id": uuid4().hex, "owner_user_id": requester_id, "snapshot_id": snapshot_id,
                  "base_date": snapshot["base_date"], "mode": snapshot["mode"], "check": check,
                  "summary": summary if check["passed"] else None, "summary_submitted": summary,
                  "created_at": datetime.now(timezone.utc).isoformat(), "snapshot": {k: v for k, v in snapshot.items() if k != "markdown"},
                  "template": template}
        note = "요약 검사 통과" if check["passed"] else "요약이 비어 있거나 검사를 통과하지 못해 양식의 나머지 항목과 출처만 저장했습니다."
        available = {"base_date", "source_notes", "data_quality", "prepared_by", "report_id"}
        if any(not row.get("missing") for row in snapshot["fx"]):
            available.add("fx_table")
        if any(not row.get("missing") for row in scoped["rates"]):
            available.add("rates")
        if check["passed"]:
            available.add("summary")
        values = report_values(scoped, summary=summary if check["passed"] else note,
                               prepared_by=requester_id, report_id=report["id"])
        report["document"] = fill_document(template, values, available)
        report["document"]["blocks"].append({"type": "paragraph", "text": note})
        await self._write("reports", report)
        return {"report_id": report["id"], "base_date": report["base_date"], "mode": report["mode"],
                "check": check, "template": {key: template[key] for key in ("id", "name", "version", "hash")},
                "document": report["document"], "text": document_text(report["document"])}
