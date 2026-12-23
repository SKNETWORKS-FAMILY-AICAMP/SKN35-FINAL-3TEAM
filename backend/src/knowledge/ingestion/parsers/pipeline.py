# -*- coding: utf-8 -*-
"""문서 파서 진입점: 파일 하나 → 구조화된 결과 (RAG 수집·프롬프트용 문서 공용).

    from knowledge.ingestion.parsers.pipeline import DocParser

    parser = DocParser()                              # 모델은 처음 쓸 때 한 번만 올린다
    r = parser.parse("원본.pdf")                            # 경로 (= doc_version.storage_path)
    r = parser.parse(data, file_name="원본.hwpx")           # 업로드 바이트 (프롬프트용 첨부)

    r.status      # ok / partial / rejected / failed      r.db_status  # ready / failed (doc_version.status)
    r.missing_pages  # partial 일 때 못 읽은 쪽 번호 (시간 제한·쪽 실패)
    r.reason      # 거절·실패 이유
    r.markdown    # 프롬프트에 바로 넣을 본문 (표는 마크다운 표)
    r.elements    # RAG 청킹용 항목 목록 (종류·글·쪽·위치·제목 경로·표 칸·표 만든 방법)
    r.log         # 단계별 처리 기록 (감사용)
    r.save_beside("원본.pdf", doc_version_id=123)    # 원본 옆 parsed/123.json

형식별 경로 (router 판별 — 확장자를 믿지 않는다)
  HWPX            → 우리 추출기 (readers.hwpx) — 원본 구조 그대로
  HWP (바이너리)  → syhwp (readers.hwp) — 암호·배포용은 거절, 머리말·꼬리말·각주는 본문과 나눔
  HWPML (XML)     → 우리 추출기 (hangul/hwpml.py) — 법제처 법령 '.hwp' 가 실제로 이 형식
  PDF · 이미지     → Docling(heron 배치, TableFormer accurate, RapidOCR) + 우리 후처리 (최종본 순서, 아래)
  XLSX            → Docling + 우리 후처리 (office/xlsx.py: 시트 이름 제목, 작은 표 → 글, 표 빈 가장자리·제목·주석 줄, 숫자 서식, 빈 수식 기록)
  DOCX            → Docling + 우리 보완 (office/docx.py: 넘기기 전 콘텐츠 컨트롤 풀기, 읽은 뒤 표 안의 표)
  PPTX·HTML·EML·CSV·MD → Docling
  그 밖(옛 Office, 암호 PDF, 알 수 없음) → 거절 + 이유

PDF·이미지 후처리 순서 (2026-11-19 최종본 = 실험 PY15 설정과 같다)
  1) 글자 충실도(낱말): 둥근 따옴표·원문자·글꼴 지문 (text_fidelity) — 표 칸 글자가 낱말에서 오므로 먼저
  2) 스캔 쪽 다시 읽기 (ocr_reread) → 그림으로 읽힌 표 (line_fill) → 그림 속 글자 꺼내기 (picture_text)
     → 모델이 쪼갠 열 잇기 (split_columns, 글자층 쪽만)
  3·4) 표 자리마다 칸 클립·선 격자·모델 중 하나를 고르고, 표가 없는 자리를 채운다 (pdf/arbiter.py).
       선 격자 후보는 문서마다 한 번만 만든다: 가상 테두리(open_edges) → 격자(line_tables) → 뭉친 칸 나누기(stacked_cells)
  5) 쪽 넘김 표 합치기 (table_merge)
  6) 글자 충실도(문서): 글 항목·표 칸의 따옴표·원문자

PDF 쪽 계획 (12-15, pdf/light_read.py)
  글자층·선을 먼저 읽어 쪽마다 종류(scan/rich/text)와 예상 시간을 낸다. 20쪽 이하거나 제한 시간 안이면 한 번에 변환(예전과 같음),
  넘으면 scan → rich → text 순서로 5쪽 묶음씩 변환하고 묶음 사이에서 멈춘다. 모델이 못 읽은 쪽은 글자층 문단과 선 격자 표로 채운다.

원칙: 예외를 밖으로 던지지 않는다. 실패도 status=failed + 이유로 돌려준다. 인터넷에서 아무것도 받지 않는다(폐쇄망).
"""
from __future__ import annotations

import json
import os
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path

# 파서 코드를 고치면 이 이름도 꼭 올린다: 저장된 파싱본은 이름이 같으면 다시 파싱하지 않고 그대로 쓴다 (tools/parse_doc.load_cache).
PARSER_VERSION = "parsers 0.5.4 (토막 세로선으로 열 나누기, 쪽마다 어긋난 열 맞춰 잇기, 이은 표의 뒤 쪽 위치 2026-12-22 / 글자층 깨진 쪽을 스캔처럼, 표 사이에서 가상 테두리 끊기·바깥 열 되살리기·나란한 상자·위아래 트인 표, 거의 빈 글자층, 두 쪽 나란히, 나란한 표·단계 상자·빈 바깥 열, 모델 표 보정은 쪼개진 열 잇기만 2026-12-21)"
PDF_READ_THREADS = 1       # docling-parse 읽기 스레드 수 (이유는 _docling)
SCHEMA = "parse_result/1"
MODELS_ENV = "PARSER_MODELS_DIR"   # 모델 폴더 (heron 배치, TableFormer, RapidOcr) — 용량이 커서 git 에 넣지 않는다
# PDF·이미지 변환 제한 시간(초) = min(TIMEOUT_CAP, TIMEOUT_BASE + TIMEOUT_PER_PAGE × 쪽 수)  (12-15)
#   왜: 600초 고정이면 긴 PDF 가 앞쪽만 읽히고 끝났다 (v7: 99쪽 중 57쪽, 40쪽 중 29쪽 — OCR 경로라 쪽당 10~20초).
#   쪽당 20초 = v7 에서 가장 느렸던 문서(생명표, 600초에 29쪽). 상한은 한 문서가 1시간을 넘지 않게.
TIMEOUT_BASE = 120.0
TIMEOUT_PER_PAGE = 20.0
TIMEOUT_CAP = 3600.0

os.environ.setdefault("HF_HUB_OFFLINE", "1")          # 폐쇄망: 실행 중 모델을 내려받지 않는다
os.environ.setdefault("TRANSFORMERS_OFFLINE", "1")


# ------------------------------------------------------------------ 결과
@dataclass
class ParseResult:
    status: str                                  # ok / partial(일부 쪽만 읽음) / rejected / failed
    reason: str = ""
    file_name: str = ""
    route: dict = field(default_factory=dict)    # format, group, handler, evidence
    pages: int | None = None
    elements: list = field(default_factory=list)
    markdown: str = ""
    log: dict = field(default_factory=dict)
    seconds: float = 0.0
    doc: object = None                      # DoclingDocument (있으면) — JSON 에는 docling_doc 로 들어간다
    missing_pages: list = field(default_factory=list)   # partial: 못 읽은 쪽 번호 (1부터)

    @property
    def db_status(self) -> str:
        """doc_version.status 값 (processing → ready / failed). partial 은 읽은 쪽을 쓸 수 있어 ready —
        일부만 읽었다는 사실은 status·missing_pages·reason 으로 남는다 (DB 스키마는 그대로)."""
        return "ready" if self.status in ("ok", "partial") else "failed"

    def to_dict(self, doc_version_id=None, include_docling: bool = True) -> dict:
        d = {"schema": SCHEMA, "parser_version": PARSER_VERSION, "doc_version_id": doc_version_id,
             "file_name": self.file_name, "status": self.status, "db_status": self.db_status, "reason": self.reason,
             "route": self.route, "pages": self.pages, "missing_pages": self.missing_pages, "seconds": self.seconds,
             "elements": self.elements, "markdown": self.markdown, "log": self.log}
        if include_docling and self.doc is not None:
            d["docling_doc"] = self.doc.export_to_dict()
        return d

    def save_beside(self, original_path, doc_version_id, include_docling: bool = True) -> Path:
        """원본 옆 parsed/{doc_version_id}.json 으로 저장하고 그 경로를 돌려준다 (파서 입출력 계약)."""
        out = Path(original_path).parent / "parsed" / f"{doc_version_id}.json"
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(self.to_dict(doc_version_id, include_docling), ensure_ascii=False), encoding="utf-8")
        return out


# ------------------------------------------------------------------ 파서
class DocParser:
    def __init__(self, models_dir: str | Path | None = None, timeout: float | None = None):
        """models_dir: 모델 폴더. 없으면 환경변수 PARSER_MODELS_DIR. 둘 다 없으면 PDF·이미지는 failed(이유: 모델 경로 없음),
        HWPX·HWP·DOCX 등 모델이 필요 없는 형식은 그대로 된다.
        timeout: PDF·이미지 변환 제한 시간(초). None(기본)이면 문서마다 쪽 수로 정한다(timeout_for). 숫자를 주면 그 값 고정
        (실험 재현용 — v7 은 600 고정이었다)."""
        m = models_dir or os.environ.get(MODELS_ENV)
        self.models = Path(m) if m else None
        self.timeout = timeout
        self._converter = None
        self._pdf_pipe = None       # PDF·이미지 공용 Docling 파이프라인 (문서마다 제한 시간만 바꿔 끼운다)
        self._ocr_engine = None
        self._heading_opts = None   # Docling 제목 단계 옵션 (묶음으로 읽은 PDF 의 제목 단계를 다시 맞출 때)

    def timeout_for(self, pages: int | None) -> float:
        """이 문서의 제한 시간(초). 고정값이 있으면 그것, 쪽 수를 모르면 상한."""
        if self.timeout is not None:
            return float(self.timeout)
        if not pages:
            return TIMEOUT_CAP
        return min(TIMEOUT_CAP, TIMEOUT_BASE + TIMEOUT_PER_PAGE * pages)

    # ---- 바깥 입구 ---------------------------------------------------------
    def parse(self, source, file_name: str | None = None) -> ParseResult:
        """source: 파일 경로 또는 바이트. 바이트면 file_name(확장자 참고용)을 준다. 예외를 던지지 않는다."""
        t0 = time.perf_counter()
        tmp = None
        try:
            if isinstance(source, (bytes, bytearray)):
                suffix = Path(file_name or "upload").suffix
                fd, tmp = tempfile.mkstemp(suffix=suffix)
                with os.fdopen(fd, "wb") as f:
                    f.write(source)
                path = Path(tmp)
                name = file_name or path.name
            else:
                path = Path(source)
                name = file_name or path.name
            res = self._parse_path(path, name)
        except Exception as e:                                  # 마지막 안전망
            res = ParseResult("failed", f"{type(e).__name__}: {str(e)[:300]}", file_name=file_name or "")
        finally:
            if tmp:
                try:
                    os.remove(tmp)
                except OSError:
                    pass
        res.seconds = round(time.perf_counter() - t0, 2)
        return res

    # ---- 형식별 경로 --------------------------------------------------------
    def _parse_path(self, path: Path, name: str) -> ParseResult:
        from knowledge.ingestion.router import Handler, route

        r = route(path)
        info = {"format": r.format, "group": r.group.value, "handler": r.handler.value, "evidence": r.evidence}
        if r.handler == Handler.REJECT:
            return ParseResult("rejected", r.reject_reason, name, info)
        kind = {Handler.HWPX_EXTRACT: "hwpx", Handler.HWP_CONVERT: "hwp", Handler.HWPML_EXTRACT: "hwpml"}.get(r.handler)
        if kind:
            return self._parse_hangul(path, name, info, kind)
        if r.handler == Handler.TEXT_EXTRACT:
            return self._parse_text(path, name, info, r.encoding)
        return self._parse_docling(path, name, info, r)

    def _parse_hangul(self, path: Path, name: str, info: dict, kind: str) -> ParseResult:
        """kind: hwpx(우리 추출기) · hwp(syhwp) · hwpml(우리 추출기, 법제처 법령 '.hwp' 가 실제로 이것)."""
        from knowledge.ingestion.parsers.hangul import builder, headings
        from knowledge.ingestion.parsers.hangul.hwp import read_hwp
        from knowledge.ingestion.parsers.hangul.hwpml import read_hwpml
        from knowledge.ingestion.parsers.hangul.hwpx import read_hwpx

        data = path.read_bytes()
        r = {"hwpx": read_hwpx, "hwp": read_hwp, "hwpml": read_hwpml}[kind](data)
        if r["status"] != "ok":
            why = r.get("reason") or {"encrypted": "암호가 걸린 문서", "distribution": "배포용 문서(읽기 제한)"}.get(r["status"], r["status"])
            return ParseResult("rejected" if r["status"] in ("encrypted", "distribution") else "failed", why, name, info)
        doc = builder.build(headings.assign(r["blocks"]), Path(name).stem)
        src = {"hwpx": "원본(HWPX)", "hwp": "원본(HWP·syhwp)", "hwpml": "원본(HWPML)"}[kind]
        return self._result(doc, name, info, {}, {"reader": src}, default_table_source=src)

    def _parse_text(self, path: Path, name: str, info: dict, encoding: str) -> ParseResult:
        """일반 텍스트: 줄을 문단으로 → 한글 경로와 같은 제목 판정(headings: 제1장·제1조 등)·문서 만들기(builder)."""
        from knowledge.ingestion.parsers.hangul import builder, headings
        from knowledge.ingestion.parsers.text import read_txt

        blocks = read_txt(path.read_bytes(), encoding)
        doc = builder.build(headings.assign(blocks), Path(name).stem)
        return self._result(doc, name, info, {}, {"reader": f"원본(TXT·{encoding})"}, default_table_source="원본(TXT)")

    def _parse_docling(self, path: Path, name: str, info: dict, r) -> ParseResult:
        from docling.datamodel.base_models import DocumentStream

        data = path.read_bytes()
        if r.encoding and r.encoding.lower().replace("-", "") not in ("utf8", "ascii"):
            data = data.decode(r.encoding, errors="replace").encode("utf-8")     # Docling 은 모르면 cp1252 로 추측한다
        if r.format in ("pdf", "image") and (self.models is None or not self.models.is_dir()):
            return ParseResult("failed", f"모델 폴더 없음 — DocParser(models_dir=...) 나 환경변수 {MODELS_ENV} 로 지정", name, info)
        pre_log = {}
        if r.format == "docx":                                  # 콘텐츠 컨트롤(체크박스·입력칸) 풀기 — 메모리에서만 (office/docx.py)
            from knowledge.ingestion.parsers.office.docx import unwrap_content_controls
            data, pre_log = unwrap_content_controls(data)
        stream_name = f"{Path(name).stem}{r.docling_ext or path.suffix}"
        if r.format == "pdf":                                   # 쪽 계획 경로: 가볍게 먼저, 모델은 시간이 허락하는 만큼 (12-15)
            broken = r.pdf.ocr_plan.full_page_pages if r.pdf else []
            return self._parse_pdf_planned(path, name, info, data, stream_name, broken)
        stream = DocumentStream(name=stream_name, stream=__import__("io").BytesIO(data))
        converter = self._docling()
        n_pages = limit = None
        if r.format == "image":                                 # 제한 시간은 PDF·이미지 파이프라인에만 있다
            n_pages = 1
            limit = self.timeout_for(n_pages)
            self._set_timeout(limit)
        conv = converter.convert(stream, raises_on_error=False)
        status = str(getattr(conv.status, "value", conv.status))
        if status not in ("success", "partial_success") or conv.document is None:
            errs = "; ".join(str(e.error_message)[:150] for e in (conv.errors or []))
            return ParseResult("failed", f"Docling 변환 실패({status}) {errs}".strip(), name, info)
        doc = conv.document
        log = {"docling": status}
        if limit is not None:
            log["timeout"] = {"pages": n_pages, "limit_s": limit}
        sources: dict[int, dict] = {}
        if r.format in ("pdf", "image"):
            log.update(self._postprocess(doc, path, data, r.format, sources))
        elif r.format == "xlsx":                                # 시트 이름·작은 표·표 영역·숫자 서식·빈 수식 보완 (office/xlsx.py)
            from knowledge.ingestion.parsers.office.xlsx import fix_xlsx
            log["xlsx"] = fix_xlsx(doc, data)
        elif r.format == "docx":                                # 표 안의 표: 빈 바깥 칸 채우기·작은 안쪽 표 지우기 (office/docx.py)
            from knowledge.ingestion.parsers.office.docx import fix_nested_tables
            log["docx"] = {"content_controls": pre_log, "nested_tables": fix_nested_tables(doc)}
        default = "모델(TableFormer)" if r.format in ("pdf", "image") else f"Docling({r.format})"
        res = self._result(doc, name, info, sources, log, default_table_source=default)
        if status == "partial_success":
            _mark_partial(res, conv, n_pages or len(doc.pages) or None, limit)
        return res

    # ---- PDF·이미지 후처리 (최종본 순서) ------------------------------------
    def _postprocess(self, doc, path: Path, raw: bytes, fmt: str, sources: dict, ev=None) -> dict:
        from knowledge.ingestion.parsers.pdf import ocr_reread
        from knowledge.ingestion.parsers.pdf.clip_tables import clip_candidates
        from knowledge.ingestion.parsers.pdf.evidence import read_evidence
        from knowledge.ingestion.parsers.pdf.arbiter import arrange_tables
        from knowledge.ingestion.parsers.pdf.line_fill import pictures_to_tables
        from knowledge.ingestion.parsers.pdf.picture_text import lift_picture_text
        from knowledge.ingestion.parsers.pdf.split_columns import join_split_columns
        from knowledge.ingestion.parsers.pdf.table_merge import merge_split_tables
        from knowledge.ingestion.parsers.pdf.text_fidelity import fix_doc

        def tag(obj, **kw):
            """표 객체에 '만든 방법'을 붙인다 (각 단계 log.items = 그 단계가 바꾸거나 넣은 표 객체, log 기록과 같은 순서)."""
            sources[id(obj)] = {**sources.get(id(obj), {}), **kw}

        log: dict = {}
        # ① 읽기 층: 선·낱말(바로잡은 것)·따옴표 글자·한컴 여부·칸 클립 그래픽 (pdf/evidence.py)
        ev = ev or read_evidence(path, raw, fmt)               # PDF 는 쪽 계획 때 이미 읽었다
        lines, words, quotes, tflog = ev.lines, ev.words, ev.quotes, ev.tflog
        # 스캔 쪽(이미지 파일, 글자층 없는 PDF 쪽) 다시 읽기
        imgs = {}
        if fmt == "image":
            imgs = ocr_reread.page_images_from_file(raw, doc)
        else:
            scan = ev.scan_pages(doc)
            if scan:
                imgs = ocr_reread.page_images_from_pdf(raw, scan)
        if imgs:
            log["ocr_reread"] = ocr_reread.reread_doc(doc, self._ocr(), imgs).pages
        if fmt == "pdf" and lines and words:                    # 그림으로 읽힌 숫자 표 → 표 (그림 글자 꺼내기보다 먼저)
            log["picture_tables"], made = pictures_to_tables(doc, ev.line_candidates())
            for t in made:
                tag(t, source="선 격자(그림 자리)")
        log["picture_text"] = lift_picture_text(doc, words if words is not None else {}).pictures
        if fmt == "pdf" and lines and words:
            log["hancom_pdf"] = ev.hancom
            if ev.underlines:                                   # 표 근거에서 뺀 글자 밑줄 수 (읽기 층)
                log["underlines"] = {pg: len(u) for pg, u in ev.underlines.items()}
            log["joined_cols"] = join_split_columns(doc, lines, words, skip=set(sources))      # 모델 표만 (pdf/split_columns.py)
            # ②→③→④: 후보(칸 클립·선 격자)를 근거 순위로 고르고, 표가 없는 자리를 채운다 (pdf/arbiter.py)
            log.update(arrange_tables(doc, ev.line_candidates(), clip_candidates(path, words, graphics=ev.graphics()), tag))
        mlog = merge_split_tables(doc, lines)
        log["table_merge"] = {"merged": mlog.merged, "refused": mlog.refused}
        if tflog is not None:
            fix_doc(doc, quotes, tflog)
            log["text_fidelity"] = {"words": tflog.words, "items": tflog.items, "cells": tflog.cells,
                                    "circled": tflog.circled, "skipped": len(tflog.skipped)}
        # ⑤ 목차 점선(탭 리더가 PDF 에서 점 글자로 남은 것) → 탭 (pdf/leaders.py, 12-11)
        from knowledge.ingestion.parsers.pdf.leaders import strip_leaders
        log["leaders"] = strip_leaders(doc)
        return log

    # ---- PDF: 쪽 계획 (12-15, B안) -------------------------------------------
    def _parse_pdf_planned(self, path: Path, name: str, info: dict, data: bytes, stream_name: str,
                           broken: list[int] = ()) -> ParseResult:
        """가볍게 먼저, 모델은 시간이 허락하는 만큼 (pdf/light_read.py).
        1) 근거(글자층 낱말·선)를 먼저 읽고 쪽마다 종류(scan/rich/text)·예상 시간을 낸다.
        2) 20쪽 이하거나 예상 시간이 제한 시간 안이면 지금처럼 한 번에 변환한다 (보통 문서는 예전과 같은 결과).
           넘으면 scan → rich → text 순서로 최대 5쪽 묶음씩 변환하고, 묶음 사이에서 남은 시간을 본다 —
           묶음 도중에 잘리지 않으니 '시간 다 쓴 뒤 읽기 순서 보정 건너뜀'도 생기지 않는다.
        3) 모델이 읽지 못한 쪽은 글자층 문단과 선 격자 표로 채운다.
        4) 글자층 쪽의 제목을 찾고, 제목 단계를 문서 전체로 다시 맞춘다 (pdf/light_headings.py).
        글자층이 없거나 거의 비었고(light_read.thin_pages) 모델도 못 돌린 쪽만 partial 의 빠진 쪽으로 남는다."""
        from docling.datamodel.base_models import DocumentStream
        from docling_core.types.doc import DoclingDocument
        from knowledge.ingestion.parsers.pdf import light_headings as lh, light_read as lr
        from knowledge.ingestion.parsers.pdf.broken_pages import pages_to_pictures
        from knowledge.ingestion.parsers.pdf.evidence import read_evidence

        io = __import__("io")
        data = pages_to_pictures(data, list(broken))           # 글자층이 깨진 쪽만 그림으로 → 아래부터는 스캔 쪽과 같다
        ev = read_evidence(path, data, "pdf")
        for p in broken:                                       # 칸 클립은 원본 파일에서 읽으므로 깨진 쪽 것은 버린다 (글자 없는 빈 표가 된다)
            ev.graphics().pop(p, None)
        n_pages = _count_pages(data)
        sizes = lr.page_sizes(data)
        n_pages = n_pages or len(sizes)
        thin = lr.thin_pages(data, ev.words, ev.lines)         # 글자층이 거의 빈 쪽: 스캔처럼 모델이 꼭 필요하다
        kinds = lr.classify_pages(n_pages, ev.words, ev.lines, thin)
        est = lr.estimate_seconds(kinds)
        limit = self.timeout_for(n_pages)
        converter = self._docling()
        plan = {"pages": n_pages, "limit_s": limit, "estimate_s": round(est), "kinds": {k: sum(1 for v in kinds.values() if v == k)
                                                                                          for k in lr.PRIORITY}, "thin_pages": sorted(thin),
                "broken_pages": list(broken)}
        statuses, missing, docs = [], set(), []
        t0 = time.perf_counter()
        if lr.read_whole(kinds, limit):                                    # 한 번에 (예전 경로)
            plan["mode"] = "whole"
            self._set_timeout(limit)
            conv = converter.convert(DocumentStream(name=stream_name, stream=io.BytesIO(data)), raises_on_error=False)
            st = str(getattr(conv.status, "value", conv.status))
            if st not in ("success", "partial_success") or conv.document is None:
                errs = "; ".join(str(e.error_message)[:150] for e in (conv.errors or []))
                return ParseResult("failed", f"Docling 변환 실패({st}) {errs}".strip(), name, info)
            statuses.append(st)
            missing |= _error_pages(conv)
            doc = conv.document
            model_pages = set(range(1, n_pages + 1)) - missing
        else:                                                  # 쪽 묶음
            plan["mode"] = "runs"
            runs, done, skipped = lr.plan_runs(kinds), [], []
            for a, b in runs:
                left = limit - (time.perf_counter() - t0)
                need = sum(lr.COST[kinds[p]] for p in range(a, b + 1))
                if left < need:                                # 이 묶음은 시간 안에 못 끝낸다 → 건너뛰고 더 작은 묶음을 본다
                    skipped.append((a, b))
                    continue
                self._set_timeout(left)
                conv = converter.convert(DocumentStream(name=stream_name, stream=io.BytesIO(data)),
                                         raises_on_error=False, page_range=(a, b))
                st = str(getattr(conv.status, "value", conv.status))
                if st not in ("success", "partial_success") or conv.document is None:
                    skipped.append((a, b))
                    continue
                statuses.append(st)
                missing |= _error_pages(conv) & set(range(a, b + 1))
                done.append((a, b, conv.document))
            plan["runs"] = [[a, b] for a, b, _ in done]
            plan["skipped_runs"] = [[a, b] for a, b in skipped]
            if not done:
                doc = DoclingDocument(name=Path(stream_name).stem)
            else:
                done.sort(key=lambda x: x[0])
                pieces = []
                for i, (a, b, d) in enumerate(done):          # 쪽 번호를 그대로 잇도록 빈 쪽은 '앞' 묶음에만 채운다
                    first = 1 if i == 0 else a                 # (뒤 묶음에도 채우면 concatenate 가 그만큼 쪽 번호를 밀어 버린다)
                    last = done[i + 1][0] - 1 if i + 1 < len(done) else n_pages
                    lr.pad_pages(d, first, last, sizes)
                    pieces.append(d)
                doc = pieces[0] if len(pieces) == 1 else DoclingDocument.concatenate(pieces)
                doc.name = Path(stream_name).stem
            model_pages = {p for a, b, _ in done for p in range(a, b + 1)} - missing
        plan["seconds_model"] = round(time.perf_counter() - t0, 1)
        lr.pad_pages(doc, 1, n_pages, sizes)
        light_pages = sorted(p for p in range(1, n_pages + 1) if p not in model_pages and (ev.words or {}).get(p))
        many_runs = plan["mode"] == "runs" and len(plan["runs"]) > 1
        styles = learner = None
        if light_pages or many_runs:                           # 글자 모양·북마크: 글자층 쪽 제목 찾기와 단계 맞추기에 쓴다
            t1 = time.perf_counter()
            try:
                styles = lh.read_styles(data)
                learner = lh.HeadingLearner(doc, model_pages, ev.words or {}, styles)
            except Exception as e:                             # 못 읽으면 제목 찾기만 건너뛴다 (글자는 그대로 채운다)
                plan["headings_error"] = f"{type(e).__name__}: {str(e)[:150]}"
            plan["seconds_styles"] = round(time.perf_counter() - t1, 1)
        n_heads = _count_headings(doc)
        added, light_tables = lr.fill_light(doc, light_pages, ev.words or {}, sizes, ev.line_candidates(), learner)
        plan["light_headings"] = _count_headings(doc) - n_heads
        # 글자층이 거의 빈 쪽은 있는 글자를 넣되, 대부분 못 읽은 것이므로 빠진 쪽으로 알린다
        unread = sorted(p for p in range(1, n_pages + 1) if p not in model_pages and (p not in light_pages or p in thin))
        if many_runs or plan["light_headings"]:                # 묶음마다 따로 정한 제목 단계를 문서 전체로 다시
            lh.relevel(doc, self._heading_opts, styles)
            plan["headings_relevelled"] = True
        plan.update({"model_pages": _page_ranges(sorted(model_pages)), "light_pages": _page_ranges(light_pages),
                     "light_items": sum(added.values()), "light_tables": len(light_tables), "unread_pages": unread})
        log = {"docling": "partial_success" if "partial_success" in statuses else (statuses[0] if statuses else "none"),
               "timeout": {"pages": n_pages, "limit_s": limit}, "page_plan": plan}
        sources: dict[int, dict] = {id(t): {"source": "선 격자(글자층 쪽)"} for t in light_tables}
        log.update(self._postprocess(doc, path, data, "pdf", sources, ev=ev))
        res = self._result(doc, name, info, sources, log, default_table_source="모델(TableFormer)")
        filled = [p for p in light_pages if p not in thin]
        if filled:
            res.reason = f"{_page_ranges(filled)}쪽은 시간 안에 모델로 못 읽어 글자층으로 읽음"
        if unread:                                             # 글자층이 없거나 거의 빈 쪽을 모델로도 못 읽음
            res.status = "partial"
            res.missing_pages = unread
            res.reason = (f"시간 제한 {limit:,.0f}초 안에 {n_pages}쪽 중 {n_pages - len(unread)}쪽만 읽음 "
                          f"(빠진 쪽: {_page_ranges(unread)} — 글자층이 없거나 거의 빈 쪽)" + (f"; {res.reason}" if res.reason else ""))
            res.log["partial"] = {"timed_out": True, "missing_pages": unread, "limit_s": limit}
        return res

    # ---- 결과 만들기 ---------------------------------------------------------
    def _result(self, doc, name: str, info: dict, sources: dict, log: dict, default_table_source: str) -> ParseResult:
        return ParseResult("ok", "", name, info, pages=len(doc.pages) or None,
                           elements=_elements(doc, sources, default_table_source), markdown=_doc_markdown(doc),
                           log=log, doc=doc)

    # ---- 무거운 것은 처음 쓸 때 한 번만 -----------------------------------------
    def _docling(self):
        if self._converter is None:
            from docling.datamodel.backend_options import ThreadedDoclingParseBackendOptions
            from docling.datamodel.base_models import InputFormat
            from docling.datamodel.pipeline_options import (HeadingHierarchyOptions, OcrMode, PdfPipelineOptions,
                                                            RapidOcrOptions, TableFormerMode)
            from docling.document_converter import DocumentConverter, ImageFormatOption, PdfFormatOption

            # use_cls=False: 줄마다 '180° 뒤집힌 글자인가' 판정하는 방향 분류를 끈다 (12-07 v6 스캔 진단).
            #   살짝 기운 스캔에서 멀쩡한 줄을 뒤집어 읽어 '이을를용' 같은 글자가 되거나 신뢰도가 낮아 버려졌다
            #   → 같은 OCR 로 껐을 때 스캔 4개 글자 재현율 0.83~0.89 → 0.965~0.976. 기울기 보정은 효과 없었다.
            ocr = RapidOcrOptions(lang=["korean"], use_cls=False)
            ocr.mode = OcrMode.DEFAULT
            o = PdfPipelineOptions(artifacts_path=str(self.models) if self.models else None, do_ocr=True, ocr_options=ocr,
                                   do_table_structure=True, document_timeout=self.timeout)
            o.table_structure_options.mode = TableFormerMode.ACCURATE
            o.heading_hierarchy_options = HeadingHierarchyOptions(enabled=True)
            self._heading_opts = o.heading_hierarchy_options
            # PDF 읽기(docling-parse) 스레드는 1개로 고정한다 (기본값은 4). 모델 스레드 수는 그대로다.
            #   기본값에서 프로세스가 통째로 죽었다(힙 손상 0xc0000374 — 예외로 잡을 수 없다). 12-15, Docling 만으로 재현:
            #   장래인구추계 1~5쪽 20번 중 기본값 4번 종료, 1개 0번.
            backend = ThreadedDoclingParseBackendOptions(parser_threads=PDF_READ_THREADS)
            self._converter = DocumentConverter(format_options={InputFormat.PDF: PdfFormatOption(pipeline_options=o, backend_options=backend),
                                                                InputFormat.IMAGE: ImageFormatOption(pipeline_options=o)})
            # 문서마다 제한 시간을 바꾸려면: Docling 은 설정(o) 값이 바뀌면 파이프라인을 새로 만든다(모델 다시 올림).
            # → 파이프라인을 한 번 만들어 두고, 그 파이프라인이 쓰는 설정만 복사본으로 바꿔 끼운다. o 는 그대로라 캐시가 유지되고,
            #   Docling 은 변환 중 pipeline_options.document_timeout 을 읽으므로 복사본 값을 바꾸면 그 문서에 적용된다.
            #   PDF·이미지는 같은 설정·같은 파이프라인 종류라 같은 객체를 쓴다. (_get_pipeline 은 Docling 내부 함수 — 판 올릴 때 확인)
            self._pdf_pipe = self._converter._get_pipeline(InputFormat.PDF)
            self._pdf_pipe.pipeline_options = o.model_copy()
        return self._converter

    def _set_timeout(self, seconds: float) -> None:
        self._pdf_pipe.pipeline_options.document_timeout = seconds

    def _ocr(self):
        if self._ocr_engine is None:
            from knowledge.ingestion.parsers.pdf import ocr_reread
            self._ocr_engine = ocr_reread.make_engine(self.models / "RapidOcr")
        return self._ocr_engine


# ------------------------------------------------------------------ 마크다운: 칸 안 줄바꿈은 <br>
def _md_br(export, tables) -> str:
    """Docling 마크다운은 표 칸 안 '\\n' 을 공백으로 바꾼다 → '4시간이상 4시간미만' 처럼 줄이 붙는다 (12-10).
    내보내는 동안만 칸 글자의 '\\n' 을 '<br>' 로 바꿨다가 되돌린다. 칸 글자(JSON)는 '\\n' 그대로 남는다."""
    saved = [(c, c.text) for t in tables for c in t.data.table_cells if c.text and "\n" in c.text]
    for c, txt in saved:
        c.text = txt.replace("\n", "<br>")
    try:
        return export()
    finally:
        for c, txt in saved:
            c.text = txt


def _doc_markdown(doc) -> str:
    from docling_core.types.doc import TableItem
    return _md_br(doc.export_to_markdown, [it for it, _ in doc.iterate_items() if isinstance(it, TableItem)])


# ------------------------------------------------------------------ 항목 목록 (청킹용)
def _elements(doc, sources: dict, default_table_source: str) -> list[dict]:
    """DoclingDocument → [{type, text, page, pages, bbox(l,t,r,b 왼쪽 위 원점), heading_path, (표면) table, (목록 항목이면) marker}] 읽는 순서대로.
    청킹용 필드 2개: marker = 목록 항목의 번호("1.", "가." 등, PDF에서 본문과 따로 나옴), 표 칸의 h = Docling이 머리행으로 본 칸."""
    from docling_core.types.doc import ListItem, PictureItem, SectionHeaderItem, TableItem, TextItem, TitleItem

    out, path = [], []                             # path: [(단계, 제목)]
    for it, _ in doc.iterate_items():
        prov = list(getattr(it, "prov", None) or [])
        pages = sorted({p.page_no for p in prov})
        bbox = None
        if prov and prov[0].page_no in doc.pages:
            b = prov[0].bbox.to_top_left_origin(doc.pages[prov[0].page_no].size.height)
            bbox = [round(b.l, 1), round(b.t, 1), round(b.r, 1), round(b.b, 1)]
        label = str(getattr(it.label, "value", it.label))
        if isinstance(it, (TitleItem, SectionHeaderItem)):
            level = 0 if isinstance(it, TitleItem) else int(getattr(it, "level", 1) or 1)
            while path and path[-1][0] >= level:
                path.pop()
            path.append((level, it.text))
        el = {"type": label, "page": pages[0] if pages else None, "pages": pages, "bbox": bbox,
              "heading_path": [t for _, t in path]}
        if isinstance(it, TableItem):
            src = sources.get(id(it), {})
            more = src.get("extra_pages") or []
            el["pages"] = sorted(set(pages) | set(more))
            el["text"] = " ".join(c.text for c in it.data.table_cells if c.text)
            el["table"] = {"rows": it.data.num_rows, "cols": it.data.num_cols, "source": src.get("source", default_table_source),
                           "cells": [{"r": c.start_row_offset_idx, "c": c.start_col_offset_idx, "rs": c.row_span,
                                      "cs": c.col_span, "text": c.text, "h": bool(c.column_header)} for c in it.data.table_cells],
                           "markdown": _md_br(lambda: it.export_to_markdown(doc), [it])}
        elif isinstance(it, PictureItem):
            el["text"] = it.caption_text(doc) if hasattr(it, "caption_text") else ""
        elif isinstance(it, TextItem):
            el["text"] = it.text
            if getattr(it, "marker", None):          # 목록 번호("1.", "가.")는 Docling 이 글에서 떼어 따로 둔다 — 청킹 번호 사다리용
                el["marker"] = it.marker
        else:
            continue
        out.append(el)
    return out


# ------------------------------------------------------------------ 제한 시간·일부만 읽음 (12-15)
def _count_pages(data: bytes) -> int | None:
    """PDF 쪽 수 (pypdfium2 — Docling 이 이미 쓰는 라이브러리). 못 세면 None."""
    try:
        import pypdfium2 as pdfium
        pdf = pdfium.PdfDocument(data)
        try:
            return len(pdf)
        finally:
            pdf.close()
    except Exception:
        return None


def _count_headings(doc) -> int:
    from docling_core.types.doc import SectionHeaderItem
    return sum(isinstance(t, SectionHeaderItem) for t in doc.texts)


def _error_pages(conv) -> set[int]:
    """Docling 변환 결과에서 못 읽은 쪽 번호 (쪽마다 page_no 가 붙은 오류)."""
    return {e.page_no for e in (getattr(conv, "errors", None) or []) if getattr(e, "page_no", None)}


def _mark_partial(res: ParseResult, conv, n_pages: int | None, limit: float | None) -> None:
    """Docling partial_success → status=partial, 못 읽은 쪽·이유를 남긴다.
    왜: 예전에는 partial_success 도 ok 로 넘겨, 시간 제한에 걸린 문서의 뒤쪽이 조용히 사라졌다 (v7 장래인구추계 58~99쪽).
    Docling 은 못 읽은 쪽마다 쪽 번호가 붙은 오류를, 시간 제한이면 TIMEOUT 오류를 하나 더 남긴다."""
    errors = list(getattr(conv, "errors", None) or [])
    missing = sorted({e.page_no for e in errors if getattr(e, "page_no", None)})
    timed_out = any(str(getattr(getattr(e, "category", None), "value", getattr(e, "category", ""))).lower() == "timeout"
                    for e in errors)
    res.status = "partial"
    res.missing_pages = missing
    read = (n_pages - len(missing)) if n_pages else None
    why = f"시간 제한 {limit:,.0f}초에 걸려" if timed_out and limit else "일부 쪽을 읽지 못해"
    span = f"{n_pages}쪽 중 {read}쪽만 읽음" if n_pages and read is not None else "일부 쪽만 읽음"
    res.reason = f"{why} {span}" + (f" (빠진 쪽: {_page_ranges(missing)})" if missing else "")
    res.log["partial"] = {"timed_out": timed_out, "missing_pages": missing, "limit_s": limit,
                          "errors": [str(getattr(e, "error_message", e))[:150] for e in errors[:5]]}


def _page_ranges(pages: list[int]) -> str:
    """[58, 59, 60, 62] → '58~60, 62'"""
    out, start, prev = [], None, None
    for p in pages:
        if start is None:
            start = prev = p
        elif p == prev + 1:
            prev = p
        else:
            out.append(f"{start}~{prev}" if prev > start else f"{start}")
            start = prev = p
    if start is not None:
        out.append(f"{start}~{prev}" if prev > start else f"{start}")
    return ", ".join(out)
