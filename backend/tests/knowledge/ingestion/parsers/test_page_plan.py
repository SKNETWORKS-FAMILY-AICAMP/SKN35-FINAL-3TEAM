"""PDF 쪽 계획 (pdf/light_read.py + pipeline._parse_pdf_planned, 12-15 B안).

가볍게 먼저(글자층), 모델은 시간이 허락하는 만큼 scan → rich → text 순서의 쪽 묶음으로, 못 읽은 쪽은 글자층 문단으로 채운다."""
import os
from pathlib import Path

import pytest
from docling_core.types.doc import CoordOrigin, DocItemLabel, DoclingDocument, Size

from knowledge.ingestion.parsers import pipeline as P
from knowledge.ingestion.parsers.pdf import light_headings as lh, light_read as lr, line_fill as lf
from knowledge.ingestion.parsers.pdf.apply import _prov
from knowledge.ingestion.parsers.pdf.line_tables import LineCandidates
from knowledge.ingestion.parsers.pdf.pdf_lines import PageLines


# ------------------------------------------------------------------ 쪽 계획 (모델 없이)
def test_classify_pages():
    words = {1: [("가", 0, 0, 1, 1)], 2: [("나", 0, 0, 1, 1)], 3: []}
    rich = PageLines(height=800, h=[(y, 0, 100) for y in range(0, 60, 10)], v=[(x, 0, 50) for x in (0, 50, 100)])
    kinds = lr.classify_pages(3, words, {1: rich, 2: PageLines(height=800)})
    assert kinds == {1: "rich", 2: "text", 3: "scan"}       # 글자층 없음 = scan, 선이 많음 = rich


def test_plan_runs_priority_and_size():
    """scan → rich → text 순서, 같은 종류 안에서는 이어진 쪽을 최대 RUN_PAGES 쪽씩."""
    kinds = {p: "text" for p in range(1, 13)}
    kinds.update({3: "scan", 7: "rich", 8: "rich"})
    runs = lr.plan_runs(kinds)
    assert runs[0] == (3, 3) and runs[1] == (7, 8)
    assert runs[2:] == [(1, 2), (4, 6), (9, 12)]
    big = lr.plan_runs({p: "text" for p in range(1, 13)})
    assert big == [(1, 5), (6, 10), (11, 12)]


def test_estimate_seconds():
    assert lr.estimate_seconds({1: "text", 2: "scan", 3: "rich"}) == lr.COST_BASE + 10 + 20 + 30


def test_short_document_is_read_whole():
    """20쪽 이하는 예상 시간이 제한을 넘어도 한 번에, 그보다 길면 예상 시간으로 정한다."""
    assert lr.read_whole({p: "rich" for p in range(1, 21)}, limit=1.0)
    long = {p: "rich" for p in range(1, 22)}
    assert not lr.read_whole(long, limit=lr.estimate_seconds(long) - 1)
    assert lr.read_whole(long, limit=lr.estimate_seconds(long))


def test_paragraphs_lines_gap_and_edges():
    """줄 사이 빈칸이 작으면 한 문단, 크면 새 문단. 쪽 위·아래 띠의 짧은 줄은 머리말·꼬리말."""
    H = 800
    w = [("통계청", 50, 10, 100, 20),                      # 머리말 띠
         ("첫째", 50, 100, 80, 112), ("줄", 85, 100, 95, 112),
         ("둘째줄", 50, 114, 100, 126),                       # 빈칸 2 → 이어짐
         ("새", 50, 200, 60, 212), ("문단", 62, 200, 90, 212),  # 빈칸 74 → 새 문단
         ("-", 380, 770, 385, 780), ("3", 390, 770, 395, 780)]  # 꼬리말 띠 (쪽 번호)
    paras = lr.paragraphs(w, H)
    assert [(t, lab) for t, _, lab in paras] == [
        ("통계청", DocItemLabel.PAGE_HEADER), ("첫째 줄 둘째줄", DocItemLabel.TEXT),
        ("새 문단", DocItemLabel.TEXT), ("- 3", DocItemLabel.PAGE_FOOTER)]


def _doc_with_pages(pages, name="t"):
    d = DoclingDocument(name=name)
    for p in pages:
        d.add_page(page_no=p, size=Size(width=600, height=800))
    return d


def test_pad_pages_keeps_numbers_through_concatenate():
    """묶음 (1~2), (5~6) 을 이을 때 앞 묶음에 3~4쪽을 빈 쪽으로 채우면 쪽 번호가 그대로 이어진다."""
    sizes = {p: (600, 800) for p in range(1, 7)}
    a, b = _doc_with_pages([1, 2], "a"), _doc_with_pages([5, 6], "b")
    lr.fill_light(a, [1], {1: [("앞", 50, 100, 80, 112)]}, sizes)
    lr.fill_light(b, [6], {6: [("뒤", 50, 100, 80, 112)]}, sizes)
    lr.pad_pages(a, 1, 4, sizes)
    m = DoclingDocument.concatenate([a, b])
    assert sorted(m.pages) == [1, 2, 3, 4, 5, 6]
    got = {it.text: it.prov[0].page_no for it, _ in m.iterate_items() if getattr(it, "text", None)}
    assert got == {"앞": 1, "뒤": 6}


def test_three_pieces_with_gaps_keep_numbers():
    """묶음 3개 (2~3), (6~6), (9~10) — 첫 묶음은 앞(1쪽)까지, 각 묶음은 다음 묶음 전까지만 빈 쪽을 채운다."""
    sizes = {p: (600, 800) for p in range(1, 11)}
    runs = [(2, 3), (6, 6), (9, 10)]
    pieces = []
    for i, (a, b) in enumerate(runs):
        d = _doc_with_pages(range(a, b + 1), f"r{i}")
        lr.fill_light(d, [a], {a: [(f"쪽{a}", 50, 100, 80, 112)]}, sizes)
        first = 1 if i == 0 else a
        last = runs[i + 1][0] - 1 if i + 1 < len(runs) else 10
        lr.pad_pages(d, first, last, sizes)
        pieces.append(d)
    m = DoclingDocument.concatenate(pieces)
    assert sorted(m.pages) == list(range(1, 11))
    got = {it.text: it.prov[0].page_no for it, _ in m.iterate_items() if getattr(it, "text", None)}
    assert got == {"쪽2": 2, "쪽6": 6, "쪽9": 9}


def test_fill_light_inserts_in_page_order():
    """채운 쪽 문단은 본문 순서에서 앞 쪽 항목 뒤·뒤 쪽 항목 앞에 들어간다."""
    sizes = {p: (600, 800) for p in range(1, 4)}
    d = _doc_with_pages([1, 3])
    for p, t in ((1, "일쪽"), (3, "삼쪽")):
        lr.fill_light(d, [p], {p: [(t, 50, 100, 80, 112)]}, sizes)
    added, tables = lr.fill_light(d, [2], {2: [("이쪽", 50, 100, 80, 112)]}, sizes)
    assert added == {2: 1} and tables == []
    order = [(it.text, it.prov[0].page_no) for it, _ in d.iterate_items() if getattr(it, "text", None)]
    assert order == [("일쪽", 1), ("이쪽", 2), ("삼쪽", 3)]


def test_fill_light_makes_ruled_table_and_keeps_text_outside():
    """선이 다 그려진 2행×3열 표 → 표 하나(칸 글자), 표 밖 낱말만 문단. 표·문단은 위→아래 순서."""
    sizes = {1: (600, 800)}
    xs, ys = (100, 200, 300, 400), (200, 230, 260)
    pl = PageLines(height=800, h=[(y, 100, 400) for y in ys], v=[(x, 200, 260) for x in xs])
    ws = [("제목", 100, 150, 140, 162),
          ("구분", 120, 208, 160, 222), ("2025", 220, 208, 260, 222), ("2026", 320, 208, 360, 222),
          ("대출", 120, 238, 160, 252), ("30,866", 220, 238, 270, 252), ("31,000", 320, 238, 370, 252),
          ("끝글", 100, 320, 140, 332)]
    d = _doc_with_pages([1])
    added, tables = lr.fill_light(d, [1], {1: ws}, sizes, LineCandidates({1: pl}, {1: ws}))
    assert len(tables) == 1 and added == {1: 3}
    t = tables[0].data
    assert (t.num_rows, t.num_cols) == (2, 3)
    assert sorted(c.text for c in t.table_cells) == sorted(["구분", "2025", "2026", "대출", "30,866", "31,000"])
    order = [getattr(it, "text", None) or "표" for it, _ in d.iterate_items() if it.label in (DocItemLabel.TEXT, DocItemLabel.TABLE)]
    assert order == ["제목", "표", "끝글"]


def test_fill_light_ignores_single_box():
    """테두리 상자 하나(칸 1개)는 표가 아니다 → 글은 문단으로."""
    sizes = {1: (600, 800)}
    pl = PageLines(height=800, h=[(200, 100, 400), (260, 100, 400)], v=[(100, 200, 260), (400, 200, 260)])
    d = _doc_with_pages([1])
    ws = {1: [("상자", 120, 220, 160, 232)]}
    added, tables = lr.fill_light(d, [1], ws, sizes, LineCandidates({1: pl}, ws))
    assert tables == [] and added == {1: 1}


# ------------------------------------------------------------------ 글자층 쪽의 제목
def _styles(pages):
    """{쪽: [(글, l, t, r, b, 글꼴)]} → 낱말과 글자 모양."""
    words = {p: [(x[0], *x[1:5]) for x in v] for p, v in pages.items()}
    st = lh.PageStyles(body=10.0)
    st.cells = {p: [(x[1], x[2], x[3], x[4], x[5], x[4] - x[2], len(x[0])) for x in v] for p, v in pages.items()}
    return words, st


def _learned_doc():
    page = [("□추진배경", 50, 100, 150, 114, "굵은체"), ("본문이길게이어지는줄", 50, 130, 500, 140, "바탕체"),
            ("□향후계획", 50, 200, 150, 214, "굵은체"), ("또다른본문이이어지는줄", 50, 230, 500, 240, "바탕체")]
    words, st = _styles({1: page, 2: [("□새로운제목", 50, 100, 160, 114, "굵은체"), ("둘째쪽본문이이어지는줄", 50, 116, 500, 126, "바탕체")]})
    d = _doc_with_pages([1, 2])
    for text, l, t, r, b, _ in (page[0], page[2]):
        d.add_heading(text, prov=_prov(d, 1, (l, t, r, b), CoordOrigin.BOTTOMLEFT))
    return d, words, st


def test_heading_shape_is_learned_from_model_pages():
    """모델이 제목으로 읽은 모양(글꼴·크기·머리 기호)과 같은 줄만 글자층 쪽에서 제목이 되고, 바로 아래 본문과 붙지 않는다."""
    d, words, st = _learned_doc()
    learner = lh.HeadingLearner(d, {1}, words, st)
    lr.fill_light(d, [2], words, {1: (600, 800), 2: (600, 800)}, None, learner)
    got = [(it.label, it.text) for it, _ in d.iterate_items() if it.prov[0].page_no == 2]
    assert got == [(DocItemLabel.SECTION_HEADER, "□새로운제목"), (DocItemLabel.TEXT, "둘째쪽본문이이어지는줄")]


def test_general_heading_rule():
    """배우지 못한 모양: 제목에만 쓰는 머리나 큰 글자만. 문장·꽉 찬 줄·표 제목은 아니다."""
    words, st = _styles({1: [("가", 50, 10, 60, 20, "바탕체")], 2: [
        ("Ⅰ.추진개요", 50, 100, 120, 110, "새글꼴"), ("1.이렇게문장으로끝난다.", 50, 130, 200, 140, "새글꼴"),
        ("[표1.현황]", 50, 160, 120, 170, "새글꼴"), ("1.오른쪽끝까지찬줄은본문이이어지는것으로본다", 50, 190, 500, 200, "새글꼴")]})
    learner = lh.HeadingLearner(_doc_with_pages([1, 2]), {1}, words, st)
    lines = [(w[0], w[1:5]) for w in words[2]]
    assert learner.page_headings(2, lines) == [True, False, False, False]


# ------------------------------------------------------------------ 실제 모델 (모델 폴더·샘플이 있을 때만)
SAMPLE = Path(__file__).resolve().parents[4] / "data" / "fixtures" / "ingestion" / "bok_fsr_202606" / "참고5_국내은행부실여신.pdf"


def _models_dir():
    m = os.environ.get(P.MODELS_ENV)
    if not m:
        env = Path(__file__).resolve().parents[4] / ".env"
        if env.exists():
            for line in env.read_text(encoding="utf-8").splitlines():
                if line.startswith(P.MODELS_ENV + "="):
                    m = line.split("=", 1)[1].strip().strip('"')
    return m if m and Path(m).is_dir() else None


needs_model = pytest.mark.skipif(_models_dir() is None or not SAMPLE.exists(), reason="모델 폴더 또는 샘플 PDF 없음 (샘플은 로컬 전용)")


@needs_model
def test_runs_mode_reads_all_pages_in_order(monkeypatch):
    """묶음 경로: 2쪽 묶음 여러 개를 이어 붙여도 쪽 번호·순서가 원본과 같고, 모든 쪽을 모델로 읽는다."""
    monkeypatch.setattr(lr, "WHOLE_PAGES", 0)
    monkeypatch.setattr(lr, "COST_BASE", 10_000.0)            # 예상 시간을 키워 묶음 경로로
    monkeypatch.setattr(lr, "COST", {"scan": 1.0, "rich": 1.0, "text": 1.0})
    monkeypatch.setattr(lr, "RUN_PAGES", 2)
    res = P.DocParser(models_dir=_models_dir(), timeout=600).parse(SAMPLE)
    plan = res.log["page_plan"]
    assert res.status == "ok" and plan["mode"] == "runs"
    assert plan["model_pages"] == "1~4" and plan["light_pages"] == "" and plan["unread_pages"] == []
    pages = [e["page"] for e in res.elements if e.get("page")]
    assert pages == sorted(pages) and set(pages) <= {1, 2, 3, 4} and 4 in pages


@needs_model
def test_runs_mode_fills_rest_with_text_layer(monkeypatch):
    """시간이 첫 묶음만큼만 있으면: 나머지 쪽은 글자층 문단으로 채우고 ok + 이유에 글자층 쪽을 남긴다."""
    monkeypatch.setattr(lr, "WHOLE_PAGES", 0)
    monkeypatch.setattr(lr, "COST_BASE", 0.0)
    monkeypatch.setattr(lr, "COST", {"scan": 599.0, "rich": 599.0, "text": 599.0})   # 쪽당 599초로 보면 600초 안에 한 쪽만
    monkeypatch.setattr(lr, "RUN_PAGES", 1)
    res = P.DocParser(models_dir=_models_dir(), timeout=600).parse(SAMPLE)          # 첫 묶음 뒤 남은 시간 < 599 → 나머지는 글자층
    plan = res.log["page_plan"]
    assert res.status == "ok" and plan["mode"] == "runs" and len(plan["runs"]) == 1
    assert plan["light_items"] > 0 and "글자층으로 읽음" in res.reason
    assert "headings_error" not in plan and plan.get("headings_relevelled", False) == (plan["light_headings"] > 0)
    light = {int(x) for part in plan["light_pages"].split(", ") for x in range(int(part.split("~")[0]), int(part.split("~")[-1]) + 1)}
    assert len(light) == 3
    assert {e["page"] for e in res.elements if e.get("page")} >= light               # 채운 쪽에도 글이 있다


@needs_model
def test_pdf_read_uses_one_thread():
    """PDF 읽기 스레드는 1개 — 기본값(4)에서 프로세스가 통째로 죽은 적이 있다 (12-15)."""
    from docling.datamodel.base_models import InputFormat
    conv = P.DocParser(models_dir=_models_dir(), timeout=600)._docling()
    assert conv.format_to_options[InputFormat.PDF].backend_options.parser_threads == 1


# ------------------------------------------------------------------ 옛 시험셋 진단에서 나온 문제 (12-16)
def _pdf(draw_text_as_picture: bool) -> bytes:
    """글자층에는 두 글자뿐인 한 쪽. draw_text_as_picture=True 면 글자층에 없는 검은 그림이 함께 있다."""
    import io

    from PIL import Image, ImageDraw
    img = Image.new("RGB", (600, 800), "white")
    if draw_text_as_picture:
        d = ImageDraw.Draw(img)
        for y in range(100, 700, 20):
            d.rectangle((60, y, 540, y + 6), fill="black")
    buf = io.BytesIO()
    img.save(buf, "PDF", resolution=72)
    return buf.getvalue()


def test_nearly_empty_text_layer_is_scan():
    """글자층이 몇 자뿐인데 보이는 잉크가 많은 쪽 = scan. 글이 짧을 뿐인 쪽은 그대로."""
    words = {1: [("제목", 60, 40, 90, 52)]}
    assert lr.thin_pages(_pdf(True), words, {}) == {1}
    assert lr.thin_pages(_pdf(False), words, {}) == set()
    assert lr.thin_pages(_pdf(True), {1: [("글" * 200, 60, 40, 540, 52)]}, {}) == set()
    assert lr.classify_pages(2, {1: words[1], 2: words[1]}, {}, thin={1}) == {1: "scan", 2: "text"}


def _two_up_words():
    ws = []
    for i in range(10):
        y = 100 + 14 * i
        ws += [(f"왼{i}", 50, y, 150, y + 10), ("가", 160, y, 350, y + 10), (f"오{i}", 450, y, 550, y + 10), ("나", 560, y, 750, y + 10)]
    return ws


def test_two_up_sheet_reads_left_half_first():
    ws = _two_up_words()
    assert lr.two_up_gutter(800, 600, ws, []) == 400
    assert lr.two_up_gutter(600, 800, ws, []) is None                                   # 세로로 긴 쪽
    assert lr.two_up_gutter(800, 600, ws + [("제목", 300, 50, 500, 62)], []) is None      # 가운데를 지나는 글
    assert lr.two_up_gutter(800, 600, ws, [((50, 90, 750, 300), None)]) is None          # 가운데를 지나는 표
    d = DoclingDocument(name="t")
    lr.fill_light(d, [1], {1: ws}, {1: (800, 600)})
    assert [t.text[:2] for t in d.texts] == ["왼0", "오0"]


def test_side_by_side_boxes_become_one_table():
    """같은 높이의 한 열 상자 두 개 → 가운데 빈 폭(화살표)까지 한 표. 행 경계가 다르면 그대로 글."""
    def page(shift):
        ys = [100, 120, 160]
        h = [(y, 50, 200) for y in ys] + [(y + shift, 260, 410) for y in ys]
        v = [(x, 100, 160) for x in (50, 200)] + [(x, 100 + shift, 160 + shift) for x in (260, 410)]
        return PageLines(height=800, h=h, v=v)
    ws = [("올해", 60, 105, 90, 115), ("내년", 270, 105, 300, 115), ("가", 60, 130, 70, 140), ("▷", 225, 130, 235, 140), ("나", 270, 130, 280, 140)]
    (box, data), = lf.line_tables_on_page(1, LineCandidates({1: page(0)}, {1: ws}))
    assert (data.num_rows, data.num_cols) == (2, 3)
    assert [c.text for c in data.table_cells] == ["올해", "", "내년", "가", "▷", "나"]
    assert lf.line_tables_on_page(1, LineCandidates({1: page(10)}, {1: ws})) == []


def test_side_by_side_boxes_are_added_where_model_read_text():
    """모델 경로: 상자 글을 문단으로 읽은 자리에 표를 넣고 그 문단은 지운다. 그 자리에 표가 이미 있으면 그대로."""
    ys = [100, 120, 160]
    pl = PageLines(height=800, h=[(y, a, b) for y in ys for a, b in ((50, 200), (260, 410))], v=[(x, 100, 160) for x in (50, 200, 260, 410)])
    ws = [("올해", 60, 105, 90, 115), ("내년", 270, 105, 300, 115), ("가", 60, 130, 70, 140), ("나", 270, 130, 280, 140)]
    d = _doc_with_pages([1])
    for text, box in (("앞", (50, 50, 100, 60)), ("올해 가", (60, 105, 90, 140)), ("내년 나", (270, 105, 300, 140)), ("뒤", (50, 200, 100, 210))):
        d.add_text(label=DocItemLabel.TEXT, text=text, prov=_prov(d, 1, box, CoordOrigin.BOTTOMLEFT))
    log, made = lf.add_side_by_side(d, LineCandidates({1: pl}, {1: ws}))
    assert log == [{"page": 1, "size": "2x3"}] and [t.text for t in d.texts] == ["앞", "뒤"]
    assert d.body.children.index(made[0].get_ref()) == 1
    assert lf.add_side_by_side(d, LineCandidates({1: pl}, {1: ws})) == ([], [])
