"""표에서 찾기·집계(query_table): 값 읽기, 조건, 집계, 표 고르기, 못 읽은 칸 알리기, 볼 수 있는 사람만."""

from datetime import date
from decimal import Decimal

import pytest
from sqlalchemy import select, update

from core.tools.table_query import TableError, TableQueryTool, as_date, as_number, as_period, overview, query, read_tables
from db.models import Chunk, DocVersion
from permission.contracts import Principal, ToolCall
from tests.conftest import needs_db
from tests.test_attachments import parsed, world  # noqa: F401 (첨부 시험의 준비물을 같이 쓴다)


def element(rows, *, place="목록", merged=()):
    cells = [{"r": r, "c": c, "rs": 1, "cs": 1, "text": str(v)} for r, row in enumerate(rows) for c, v in enumerate(row)]
    return {"type": "table", "page": 1, "heading_path": [place], "table": {"rows": len(rows), "cols": len(rows[0]), "cells": cells + list(merged)}}


HEAD = ["물품", "수량", "금액(원)", "구입일", "반납일"]
ROWS = [["의자", "3", "1,200,000", "2026-03-02", "2027-03-02"], ["책상", "10", "350,000원", "2026. 4. 1.", "2027년 4월 1일"],
        ["모니터", "2", "(50,000)", "2027-03-05", "2028-03-05"], ["의자", "1", "400,000", "2026-05-01", "미정"]]


def sums(out):
    return {name: value["합계"] for name, value in out.get("stats", {}).items()}


def tables(*elements):
    return read_tables({"elements": list(elements)})


@pytest.mark.parametrize("text,value", [("1,250,000", 1250000), ("35,000원", 35000), ("(1,200)", -1200), ("△5.5%", Decimal("-5.5")),
                                        ("3억", 300000000), ("2백만원", 2000000), ("0.15", Decimal("0.15"))])
def test_numbers(text, value):
    assert as_number(text) == value


@pytest.mark.parametrize("text", ["1억 5천만", "2027-01-09", "A-100", "12,34", "(500", "", "미정"])
def test_not_a_single_number(text):
    assert as_number(text) is None


@pytest.mark.parametrize("text", ["2027-01-09", "2027.1.9", "2027. 1. 9.", "2027년 1월 9일", "27.01.09", "20270109", "2027-01-09 00:00:00", "2027/01/09(토)"])
def test_dates(text):
    assert as_date(text) == date(2027, 1, 9)


def test_bad_dates():
    assert as_date("2027-13-01") is None and as_date("3.5") is None and as_date("2027-01") is None


def test_period_uses_only_the_named_column():
    out = query(tables(element([HEAD, *ROWS])), conditions=[{"column": "반납일", "op": ">=", "value": "2027-03-01"},
                                                            {"column": "반납일", "op": "<=", "value": "2027-04-30"}],
                columns=["물품", "반납일"], number_columns=["금액"])
    assert (out["total_rows"], out["matched_rows"], sums(out)) == (4, 2, {"금액": "1,550,000"})
    assert "모니터" not in out["rows"] and "책상" in out["rows"] and out["next_offset"] is None
    assert out["unreadable"] == {"반납일": {"count": 1, "examples": ["미정"]}} and "unreadable" in out["hint"]


def test_sums_and_order_are_done_without_asking():
    period = [{"column": "구입일", "op": ">=", "value": "2026-04-01"}]
    out = query(tables(element([HEAD, *ROWS])), conditions=period, columns=["물품", "금액(원)", "구입일"])
    assert sums(out) == {"금액(원)": "700,000"} and out["sorted_by"].startswith("구입일 작은")  # 숫자로 읽히는 열만
    assert [line.split(" | ")[0] for line in out["rows"].splitlines()[2:]] == ["| 책상", "| 의자", "| 모니터"]
    assert "sorted_by" not in query(tables(element([HEAD, *ROWS])))  # 크기로 찾지 않으면 표 순서 그대로
    march, april = element([HEAD, *ROWS[:2]], place="3월"), element([HEAD, *ROWS[2:]], place="4월")
    assert sums(query(tables(march, april))) == {"수량": "16", "금액(원)": "1,900,000"}


TODAY = date(2026, 12, 23)  # 수요일


@pytest.mark.parametrize("text,first,last", [
    ("다음 달", (2027, 1, 1), (2027, 1, 31)), ("이번달", (2026, 12, 1), (2026, 12, 31)), ("지난 달", (2026, 11, 1), (2026, 11, 30)),
    ("2028-02", (2028, 2, 1), (2028, 2, 29)), ("2027년 1월", (2027, 1, 1), (2027, 1, 31)), ("내년", (2027, 1, 1), (2027, 12, 31)),
    ("이번 주", (2026, 12, 21), (2026, 12, 27)), ("오늘+30일", (2027, 1, 22), (2027, 1, 22)), ("7일 전", (2026, 12, 16), (2026, 12, 16)), ("today-7일", (2026, 12, 16), (2026, 12, 16)),
    ("2027-01-09", (2027, 1, 9), (2027, 1, 9))])
def test_periods_are_resolved_by_code(text, first, last):
    assert as_period(text, TODAY) == (date(*first), date(*last))


def test_relative_period_condition():
    t = tables(element([HEAD, *ROWS]))
    out = query(t, conditions=[{"column": "반납일", "op": "=", "value": "내년"}], today=TODAY)
    assert out["matched_rows"] == 2 and out["conditions"] == ["반납일 = 내년(2027-01-01~2027-12-31)"] and out["today"] == "2026-12-23"
    assert query(t, conditions=[{"column": "반납일", "op": ">", "value": "내년"}], today=TODAY)["matched_rows"] == 1  # 내년이 지난 뒤
    with pytest.raises(TableError, match="다음 달"):
        query(t, conditions=[{"column": "반납일", "op": ">=", "value": "0"}], today=TODAY)  # 0건으로 답하지 않고 고치게 한다


def test_any_of_several_values():
    t = tables(element([HEAD, *ROWS]))
    for value in ("책상, 모니터", ["책상", "모니터"]):
        assert query(t, conditions=[{"column": "물품", "op": "in", "value": value}])["matched_rows"] == 2


def test_average_and_extremes_of_matched_rows_with_share():
    out = query(tables(element([HEAD, *ROWS])), conditions=[{"column": "물품", "op": "=", "value": "의자"}], number_columns=["금액(원)"])
    assert out["stats"]["금액(원)"] == {"합계": "1,600,000", "평균": "800,000", "최대": "1,200,000", "최소": "400,000", "표 전체 합계에서 이 조건에 맞은 줄이 차지하는 %": "84.21"}


def test_computed_columns():
    t = tables(element([HEAD, *ROWS]))
    period = {"name": "대여일수", "left": "반납일", "op": "-", "right": "구입일"}
    out = query(t, computed=[period], conditions=[{"column": "대여일수", "op": ">", "value": "365"}], columns=["물품", "대여일수"])
    assert out["matched_rows"] == 1 and "| 모니터 | 366 |" in out["rows"]
    assert out["unreadable"]["대여일수"]["count"] == 1  # 반납일이 '미정'인 줄
    price = query(t, computed=[{"name": "단가", "left": "금액", "op": "/", "right": "수량"}], columns=["물품", "단가"])
    assert "| 의자 | 400,000 |" in price["rows"] and "| 책상 | 35,000 |" in price["rows"]
    with pytest.raises(TableError, match="일수로"):
        query(t, computed=[period], conditions=[{"column": "대여일수", "op": ">", "value": "2년"}])
    with pytest.raises(TableError, match="있는 열"):
        query(t, computed=[{"name": "x", "left": "없는 열", "op": "-", "right": "구입일"}])


def test_compare_two_columns():
    rows = [["가", "120", "100", "2027-01-05", "2027-01-01"], ["나", "80", "100", "2027-01-01", "2027-01-05"], ["다", "100", "100", "2027-01-01", ""]]
    t = tables(element([["이름", "쓴 돈", "한도", "끝난 날", "기한"], *rows]))
    over = query(t, conditions=[{"column": "쓴 돈", "op": ">", "value": "한도"}], columns=["이름"])
    assert over["matched_rows"] == 1 and "| 가 |" in over["rows"] and over["conditions"] == ["쓴 돈 > 한도"]
    assert query(t, conditions=[{"column": "쓴 돈", "op": "=", "value": "한도"}], columns=["이름"])["matched_rows"] == 1
    late = query(t, conditions=[{"column": "끝난 날", "op": ">", "value": "기한"}], columns=["이름"])
    assert late["matched_rows"] == 1 and "unreadable" not in late  # 기한이 빈칸인 줄은 못 읽은 게 아니라 비교할 값이 없는 것
    with pytest.raises(TableError, match="열끼리"):
        query(t, conditions=[{"column": "이름", "op": ">", "value": "한도"}])


def test_refuses_when_a_value_in_the_question_is_not_a_condition():
    t = tables(element([[*HEAD, "빌려준 물품"], *[[*r, "의자"] for r in ROWS], ["책상", "1", "10", "2026-06-01", "2027-06-01", "모니터"]]))
    ask = {"number_columns": ["금액(원)"], "question": "책상 금액 평균이 얼마야?"}
    with pytest.raises(TableError, match='"value": "책상"'):
        query(t, **ask)
    assert query(t, **ask, skip_question_check=True)["not_in_conditions"] == [{"column": "물품", "values": ["책상"]}]
    assert query(t, **ask, conditions=[{"column": "물품", "op": "=", "value": "책상"}])["matched_rows"] == 2
    assert query(t, group_by="물품", question="책상은 물품 중 몇 번째로 많아?")["groups"]
    # 열 이름에도 들어 있는 말은 그 열을 말한 것일 수 있어 막지 않는다
    state = tables(element([["번호", "완료일", "상태"], ["가", "2027-01-01", "완료"], ["나", "2027-01-02", "보류"]]))
    assert query(state, question="완료까지 얼마나 걸려?")["matched_rows"] == 2
    # 같은 값이 다른 열에도 있으면 한 열에만 써도 된다
    assert query(t, question="의자는 몇 건?", conditions=[{"column": "물품", "op": "=", "value": "의자"}])["matched_rows"] == 2


def test_refuses_a_period_that_differs_from_the_question():
    t = tables(element([HEAD, *ROWS]))

    def ask(question="내년에 반납할 물건은?", **condition):
        return query(t, conditions=[{"column": "반납일", **condition}], question=question, today=TODAY)["matched_rows"]

    with pytest.raises(TableError, match="2027-01-01~2027-12-31"):
        ask(op="=", value="2025")
    assert ask(op="=", value="내년") == ask(op="contains", value="내년") == 2 and ask(op=">=", value="2027-01-01") == 3
    assert ask(op=">=", value="2028-01-01") == 1  # 바로 뒤부터도 그 기간을 기준으로 한 것
    with pytest.raises(TableError):  # 바로 앞 기간의 끝이 하루 옆이라고 통과시키지 않는다
        query(t, question="내년에 반납할 물건은?", today=TODAY, conditions=[{"column": "반납일", "op": ">=", "value": "2026-01-01"},
                                                                   {"column": "반납일", "op": "<=", "value": "2026-12-31"}])
    assert ask("올해와 내년을 비교해 줘", op="=", value="올해") == 0  # 말한 기간 중 하나면 된다
    assert ask("내년 말고 2025년 것은?", op="=", value="2025") == 0  # 다른 기간도 말한 질문은 막지 않는다
    assert ask(op="contains", value="2027-0") == 1  # 날짜 칸을 글자로 찾아도 멈추지 않는다 ('2027년 4월'은 그 글자가 아니다)


def test_comparing_a_column_with_itself_is_a_mistake():
    with pytest.raises(TableError, match="자기 자신"):
        query(tables(element([HEAD, *ROWS])), conditions=[{"column": "금액", "op": ">", "value": "금액(원)"}])


def test_blank_cells():
    t = tables(element([["이름", "반납일"], ["가", "2027-01-01"], ["나", ""], ["다", "-"], ["라", "2027-02-01"]]))
    for condition in ({"op": "empty"}, {"op": "=", "value": ""}):
        assert query(t, conditions=[{"column": "반납일", **condition}])["matched_rows"] == 2
    assert query(t, conditions=[{"column": "반납일", "op": "not_empty"}])["matched_rows"] == 2
    with pytest.raises(TableError, match="empty"):  # 0건으로 답하지 않고 고치게 한다
        query(t, conditions=[{"column": "반납일", "op": "=", "value": "비어있음"}])


def test_computed_column_with_mostly_blank_cells():
    """아직 안 끝난 줄이 절반을 넘어도 끝난 줄의 기간은 숫자로 견준다. 빈칸은 못 읽은 칸으로 세지 않는다."""
    t = tables(element([["번호", "시작", "끝"], ["가", "2027-01-01", "2027-01-31"], ["나", "2027-01-01", ""], ["다", "2027-01-02", ""], ["라", "2027-01-03", "-"]]))
    period = [{"name": "기간", "left": "끝", "op": "-", "right": "시작"}]
    out = query(t, computed=period, conditions=[{"column": "기간", "op": ">=", "value": "20"}], columns=["번호", "기간"])
    assert out["matched_rows"] == 1 and "| 가 | 30 |" in out["rows"] and "unreadable" not in out
    assert query(t, computed=period, conditions=[{"column": "기간", "op": "empty"}])["matched_rows"] == 3


def test_limit_keeps_ties_and_counts_everything():
    rows = [["가", "3"], ["나", "1"], ["다", "2"], ["라", "1"]]
    out = query(tables(element([["이름", "값"], *rows])), sort_by="값", limit=1)
    assert out["rows"].splitlines()[2:] == ["| 나 | 1 |", "| 라 | 1 |"] and out["matched_rows"] == 4 and out["next_offset"] is None


def test_words_never_outrank_numbers_when_sorting():
    """숫자 열에 섞인 '확인중' 같은 글은 큰 값부터든 작은 값부터든 숫자 뒤, 빈칸은 맨 뒤."""
    t = tables(element([["이름", "값"], ["가", "확인중"], ["나", "5"], ["다", ""], ["라", "30"], ["마", "12"]]))
    for descending, order in ((True, "라마나가다"), (False, "나마라가다")):
        rows = query(t, sort_by="값", descending=descending, columns=["이름"])["rows"].splitlines()[2:]
        assert "".join(row.strip("| ") for row in rows) == order


def test_no_match_shows_what_the_column_holds():
    out = query(tables(element([HEAD, *ROWS])), conditions=[{"column": "물품", "op": "=", "value": "소파"}])
    assert out["matched_rows"] == 0 and out["column_examples"] == {"물품": ["의자", "책상", "모니터"]}


def test_text_and_number_conditions():
    t = tables(element([HEAD, *ROWS]))
    assert query(t, conditions=[{"column": "물품", "op": "=", "value": "의자"}])["matched_rows"] == 2
    assert query(t, conditions=[{"column": "물품", "op": "!=", "value": "의자"}])["matched_rows"] == 2
    assert query(t, conditions=[{"column": "물품", "op": "contains", "value": "모니"}])["matched_rows"] == 1
    assert query(t, conditions=[{"column": "금액(원)", "op": ">", "value": "350000"}])["matched_rows"] == 2
    assert query(t, conditions=[{"column": "금액(원)", "op": "=", "value": "350,000"}])["matched_rows"] == 1  # 표기가 달라도 같은 값


def test_group_sort_and_paging(monkeypatch):
    t = tables(element([HEAD, *ROWS]))
    out = query(t, group_by="물품", number_columns=["금액(원)"])
    assert out["groups"][0] == {"물품": "의자", "rows": 2, "금액(원)": {"합계": "1,600,000", "평균": "800,000", "최대": "1,200,000", "최소": "400,000",
                                                                 "맞은 줄 합계에서 이 묶음이 차지하는 %": "84.21"}} and "rows" not in out
    monkeypatch.setattr("core.tools.table_query.PAGE_ROWS", 3)
    out = query(t, sort_by="금액(원)", descending=True, columns=["물품", "금액(원)"], number_columns=["금액(원)"])
    assert out["rows"].splitlines()[2] == "| 의자 | 1,200,000 |" and out["next_offset"] == 3
    assert out["matched_rows"] == 4 and sums(out) == {"금액(원)": "1,900,000"}  # 건수·합계는 돌려준 쪽이 아니라 전체
    last = query(t, sort_by="금액(원)", descending=True, columns=["물품"], offset=3)
    assert "모니터" in last["rows"] and last["next_offset"] is None


def test_long_answers_are_split_and_nothing_is_lost(monkeypatch):
    monkeypatch.setattr("core.tools.table_query.PAGE_CHARS", 300)
    t = tables(*[element([["이름", "설명"], *[[f"{k}-{i}", "가" * 90] for i in range(5)]], place=f"{k}장") for k in range(6)])
    seen, offset = [], 0
    while offset is not None:
        part = overview(t, offset)
        seen, offset = seen + [x["table"] for x in part["tables"]], part["next_offset"]
    assert seen == [1, 2, 3, 4, 5, 6] and "…" in part["tables"][0]["sample"][0][1]
    names, offset = [], 0
    while offset is not None:
        part = query(t, table=2, offset=offset)
        assert part["matched_rows"] == 5
        names, offset = names + [line.split(" | ")[0] for line in part["rows"].splitlines()[2:]], part["next_offset"]
    assert names == [f"| 1-{i}" for i in range(5)]


def test_total_rows_and_repeated_headers_are_not_data():
    out = query(tables(element([HEAD, *ROWS[:2], HEAD, *ROWS[2:], ["합 계", "16", "1,900,000", "", ""]])), number_columns=["금액(원)"])
    assert out["total_rows"] == 4 and sums(out) == {"금액(원)": "1,900,000"} and out["skipped_total_rows"] == 1


def test_same_columns_are_joined_and_different_ones_need_a_choice():
    march, april = element([HEAD, *ROWS[:2]], place="3월"), element([HEAD, *ROWS[2:]], place="4월")
    out = query(tables(march, april), number_columns=["금액(원)"])
    assert out["total_rows"] == 4 and [t["place"] for t in out["tables"]] == ["3월", "4월"]
    summary = element([["물품", "금액(원)", "비고"], ["의자", "1,600,000", ""], ["책상", "350,000", ""]], place="요약")
    with pytest.raises(TableError, match="table 번호"):
        query(tables(march, summary), number_columns=["금액(원)"])
    assert sums(query(tables(march, summary), number_columns=["금액(원)"], table=2)) == {"금액(원)": "1,950,000"}


def test_mistakes_tell_how_to_fix():
    t = tables(element([HEAD, *ROWS]))
    with pytest.raises(TableError, match="반납일"):  # 있는 열을 알려 준다
        query(t, conditions=[{"column": "만기일", "op": "=", "value": "2027-01-01"}])
    with pytest.raises(TableError, match="YYYY-MM-DD"):
        query(t, conditions=[{"column": "반납일", "op": ">", "value": "곧"}])
    with pytest.raises(TableError, match="column"):
        query(t, conditions=[{"column": "반납일", "op": "사이", "value": "1"}])
    with pytest.raises(TableError, match="3번 표"):
        query(t, table=3)


def test_overview_title_rows_and_duplicate_names():
    sheet = element([["비품 현황", "", "", ""], ["(단위: 천원)", "", "", ""], ["물품", "금액", "금액", ""], ["의자", "5", "6", "x"], ["책상", "7", "8", "y"]])
    first = overview(tables(sheet))["tables"][0]
    assert first["columns"] == ["물품", "금액", "금액 (2)", "4번째 열"] and "천원" in first["note"] and first["total_rows"] == 2


@needs_db
async def test_only_readers_can_query_and_flagged_text_stays_out(world):  # noqa: F811
    result = parsed()
    result.elements.append(element([HEAD, *ROWS]))
    doc_id = await world.upload(result=result)

    async def ask(name, **args):
        return await TableQueryTool(session_factory=world.sessions).run(
            ToolCall("c", "query_table", {"file_id": str(doc_id), **args}, Principal(f"t-{name}"), "s"))

    assert (await ask("owner")).data["tables"][0]["columns"] == HEAD
    out = (await ask("owner", conditions='[{"column": "물품", "op": "=", "value": "의자"}]', number_columns="금액(원)")).data  # 글자로 온 배열
    assert out["matched_rows"] == 2 and sums(out) == {"금액(원)": "1,600,000"} and out["doc_id"] == str(doc_id)
    assert "있는 열" in (await ask("owner", sort_by="없는 열")).content
    assert (await ask("owner", table=1, group_by="null", sort_by="null")).data["matched_rows"] == len(ROWS)  # 비울 자리에 적은 "null"
    assert not (await ask("peer")).ok and not (await ask("owner", file_id="x")).ok

    # 지시문 판정에 걸린 문단이 있으면 표로도 내보내지 않는다 (parse_doc 이 그 문단을 빼고 읽는다)
    async with world.sessions() as s:
        version = await s.scalar(select(DocVersion.id).where(DocVersion.doc_id == doc_id))
        await s.execute(update(Chunk).where(Chunk.doc_version_id == version, Chunk.chunk_index == 0).values(flagged="A1"))
        await s.commit()
    refused = await ask("owner")
    assert not refused.ok and "parse_doc" in refused.content
