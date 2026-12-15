"""목차 점선 지우기 (parsers/pdf/leaders.py) + 청커가 탭 목차 줄을 알아보는지."""
from types import SimpleNamespace

from knowledge.ingestion.chunkers.structure import LEADER
from knowledge.ingestion.parsers.pdf.leaders import strip_leaders, strip_leaders_text


def test_leader_run_becomes_tab():
    assert strip_leaders_text("1. 가구특성 ·································· 3") == "1. 가구특성\t3"
    assert strip_leaders_text("Ⅱ. 자산 . . . . . . . 8") == "Ⅱ. 자산\t8"
    assert strip_leaders_text("부록 …………… 12") == "부록\t12"


def test_short_dots_and_numbers_kept():
    for s in ["그래서...", "1.2.3 절", "가.나.다", "0.327 → 0.325", "※ 예시 화면 ※"]:
        assert strip_leaders_text(s) == s


def test_dots_only_becomes_empty_and_trailing_tab_dropped():
    assert strip_leaders_text("...........") == ""
    assert strip_leaders_text("제목 ··········") == "제목"


def test_strip_leaders_on_doc_updates_text_and_orig():
    a = SimpleNamespace(text="2. 자산의 분포 ·········· 5", orig="2. 자산의 분포 ·········· 5")
    b = SimpleNamespace(text="본문 그대로", orig="본문 그대로")
    log = strip_leaders(SimpleNamespace(texts=[a, b]))
    assert (a.text, a.orig, b.text) == ("2. 자산의 분포\t5", "2. 자산의 분포\t5", "본문 그대로")
    assert log["items"] == 1 and log["chars"] > 0


def test_strip_leaders_in_table_cells():
    cell = SimpleNamespace(text="3. 금융자산의 분포 ················ 7")
    doc = SimpleNamespace(texts=[], tables=[SimpleNamespace(data=SimpleNamespace(table_cells=[cell]))])
    log = strip_leaders(doc)
    assert cell.text == "3. 금융자산의 분포\t7" and log["cells"] == 1


def test_chunker_sees_tab_toc_line():
    assert LEADER.search("1. 가구특성\t3")
    assert LEADER.search("1. 가구특성 ········ 3")       # 예전 모양도 그대로
    assert not LEADER.search("가구 수는 3")
