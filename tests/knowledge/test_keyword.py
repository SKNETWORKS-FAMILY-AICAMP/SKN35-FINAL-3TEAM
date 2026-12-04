"""낱말 검색(BM25)·순위 합치기(RRF) 확인 (knowledge.keyword). DB 없이 돈다."""

import pytest

from knowledge.keyword import KeywordIndex, rrf, tokens


def test_article_numbers_become_one_word():
    assert "제14조" in tokens("여신규정 제14조 내용") and "제14조" in tokens("14조가 뭐야")
    assert "제37조의4" in tokens("제 37 조의 4(신용회복지원)")
    assert not any(t.startswith("제1조") for t in tokens("1조원 이상 대출"))   # 금액은 조 번호가 아니다


def test_hangul_bigrams_and_latin_words():
    t = tokens("AML보고책임자는 FIU 에 보고")
    assert {"aml", "fiu", "보고", "고책", "책임", "임자"} <= set(t)
    assert "에" not in t and "a" not in tokens("a 등급")   # 한 글자 낱말은 뺀다
    assert "예금규정" in tokens("기업은행 예금규정") and "예금규정" not in tokens("입출금이자유로운예금규정")  # 붙은 글 전체


ENTRIES = [
    (1, 10, "제38조(명의변경절차) 상속의 경우 유언서검인조서와 상속인 확인 서류를 받는다."),
    (2, 10, "제21조(예금잔액증명서 발급) 예금잔액증명서 발급신청서를 받고 본인 여부를 확인한다."),
    (3, 20, "제9조(대리인과의 거래) 대리인이 거래할 때에는 대리인지정신고서를 받는다. 본인 여부를 확인한다."),
]


def test_rare_exact_word_ranks_its_chunk_first():
    index = KeywordIndex(ENTRIES)
    assert index.search("유언서검인조서는 어떤 경우에 받아?", 3)[0][0] == 1
    assert index.search("예금규정 제21조가 뭐야?", 3)[0][0] == 2
    assert index.search("연차휴가 며칠", 3) == []          # 문서에 없는 낱말뿐이면 아무것도 없다


def test_search_inside_pinned_docs_only():
    index = KeywordIndex(ENTRIES)
    assert [c for c, _ in index.search("본인 여부를 확인", 3, doc_ids=[20])] == [3]
    assert index.search("본인 여부를 확인", 3, doc_ids=[]) == []


def test_empty_index():
    assert KeywordIndex([]).search("아무거나", 5) == []


def test_rrf_adds_reciprocal_ranks_with_weights():
    assert rrf([1, 2, 3], [2, 3]) == [2, 3, 1]               # 두 목록 모두 앞쪽인 2 가 1등
    assert rrf([1, 2], [2, 1]) == [1, 2]                     # 점수가 같으면 먼저 준 목록 순서
    assert rrf([1, 2, 3], [3], weights=[1.0, 0.5]) == [3, 1, 2]   # 두 목록에 모두 있으면 무게가 낮아도 올라온다
    assert rrf([1, 2, 3], [9], weights=[1.0, 0.5]) == [1, 2, 3, 9]   # 낱말에만 있는 것은 벡터 후보를 못 넘는다
    with pytest.raises(ValueError):
        rrf([1], [2], weights=[1.0])
