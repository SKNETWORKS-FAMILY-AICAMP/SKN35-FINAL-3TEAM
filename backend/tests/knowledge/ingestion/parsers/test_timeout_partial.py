"""쪽 수 비례 제한 시간 + 시간 제한에 걸린 문서를 partial 로 남기기 (pipeline.py, 12-15)."""
import os
from pathlib import Path
from types import SimpleNamespace

import pytest
from docling.datamodel.base_models import DoclingComponentType, ErrorItem, FailureCategory

from knowledge.ingestion.parsers import pipeline as P
from knowledge.ingestion.parsers.pipeline import DocParser, ParseResult


def test_timeout_formula():
    p = DocParser(models_dir="없음")
    assert p.timeout_for(2) == 160            # 120 + 20×2
    assert p.timeout_for(40) == 920
    assert p.timeout_for(99) == 2100
    assert p.timeout_for(500) == P.TIMEOUT_CAP   # 상한
    assert p.timeout_for(None) == P.TIMEOUT_CAP  # 쪽 수를 모르면 상한


def test_fixed_timeout_wins():
    assert DocParser(models_dir="없음", timeout=600).timeout_for(99) == 600   # 실험 재현용 고정값


def test_page_ranges():
    assert P._page_ranges([58, 59, 60, 62, 70, 71]) == "58~60, 62, 70~71"
    assert P._page_ranges([5]) == "5"
    assert P._page_ranges([]) == ""


def _err(msg, category=FailureCategory.UNKNOWN, page_no=None):
    return ErrorItem(component_type=DoclingComponentType.PIPELINE, module_name="StandardPdfPipeline",
                     error_message=msg, category=category, page_no=page_no)


def test_timeout_marks_partial():
    """Docling 이 시간 제한으로 끊으면: 못 읽은 쪽마다 쪽 번호 오류 + TIMEOUT 오류 하나 → partial, 빠진 쪽, 이유."""
    errors = [_err("document timeout exceeded", page_no=n) for n in range(58, 100)]
    errors.append(_err("Pipeline stage timeout: processed 57/99 pages", category=FailureCategory.TIMEOUT))
    res = ParseResult("ok", "", "장래인구추계.pdf", log={"docling": "partial_success"})
    P._mark_partial(res, SimpleNamespace(errors=errors), 99, 2100.0)
    assert res.status == "partial"
    assert res.missing_pages == list(range(58, 100))
    assert res.reason == "시간 제한 2,100초에 걸려 99쪽 중 57쪽만 읽음 (빠진 쪽: 58~99)"
    assert res.log["partial"]["timed_out"] is True
    assert res.db_status == "ready"                       # 읽은 쪽은 쓸 수 있다
    d = res.to_dict(include_docling=False)
    assert d["status"] == "partial" and d["missing_pages"][0] == 58


def test_page_failure_without_timeout():
    res = ParseResult("ok", "", "a.pdf")
    P._mark_partial(res, SimpleNamespace(errors=[_err("bad page", page_no=3)]), 10, 320.0)
    assert res.status == "partial" and res.missing_pages == [3]
    assert res.reason == "일부 쪽을 읽지 못해 10쪽 중 9쪽만 읽음 (빠진 쪽: 3)"
    assert res.log["partial"]["timed_out"] is False


def test_ok_and_failed_db_status_unchanged():
    assert ParseResult("ok").db_status == "ready"
    assert ParseResult("failed").db_status == "failed"
    assert ParseResult("rejected").db_status == "failed"


def _models_dir():
    m = os.environ.get(P.MODELS_ENV)
    if not m:
        env = Path(__file__).resolve().parents[4] / ".env"
        if env.exists():
            for line in env.read_text(encoding="utf-8").splitlines():
                if line.startswith(P.MODELS_ENV + "="):
                    m = line.split("=", 1)[1].strip().strip('"')
    return m if m and Path(m).is_dir() else None


@pytest.mark.skipif(_models_dir() is None, reason="모델 폴더(PARSER_MODELS_DIR) 없음")
def test_timeout_change_reuses_pipeline():
    """문서마다 제한 시간을 바꿔도 Docling 파이프라인(모델)을 새로 만들지 않는다. PDF·이미지는 같은 파이프라인."""
    from docling.datamodel.base_models import InputFormat
    p = DocParser(models_dir=_models_dir())
    conv = p._docling()
    first = p._pdf_pipe
    p._set_timeout(160.0)
    assert conv._get_pipeline(InputFormat.PDF) is first
    p._set_timeout(2100.0)
    assert conv._get_pipeline(InputFormat.PDF) is first
    assert conv._get_pipeline(InputFormat.IMAGE) is first
    assert first.pipeline_options.document_timeout == 2100.0
    assert len(conv.initialized_pipelines) == 1
