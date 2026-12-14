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


# ── 드문 낱말 (2026-12-09): 글자 그대로 든 청크가 몇 개뿐이면 후보에 꼭 넣는다 ─────

def test_rare_terms_keeps_long_words_and_strips_particles():
    from knowledge.keyword import rare_terms
    assert rare_terms("금융거래목적확인서 받으면 거래 풀어줘?") == ["금융거래목적확인서"]
    assert "취하증명서" in rare_terms("취하증명서를 내면 돌려줘?")
    assert rare_terms("고객정보 유출되면?") == []   # 5글자 미만은 보지 않는다


def test_rare_exact_finds_only_rare_exact_matches():
    from knowledge.keyword import KeywordIndex
    common = [(i, 1, f"거래중지 계좌 안내 {i}") for i in range(10)]
    index = KeywordIndex(common + [(100, 2, "금융거래목적확인서 를 받은 경우 해제한다"), (101, 3, "다른 조문")])
    assert index.rare_exact("금융거래목적확인서 받으면 풀어줘?") == [100]       # 띄어쓰기는 무시하고 찾는다
    assert index.rare_exact("금융거래목적확인서 받으면?", doc_ids=[1]) == []    # 볼 수 있는 문서 안에서만
    assert index.rare_exact("거래중지계좌는?") == []                            # 10개에 든 흔한 말은 넣지 않는다


# ── 문서 이름 + 조 번호 (2026-12-09): "예금규정 제37조가 뭐야?" 는 그 문서의 그 조를 후보에 꼭 넣는다 ─────

ARTICLE_ENTRIES = [
    (1, 10, "사고신고를 철회할 때는 …", "기업은행 예금규정", ["제5장 제신고", "제37조(사고신고의 철회)"]),
    (2, 10, "… 제37조에 따라 처리한다", "기업은행 예금규정", ["제5장 제신고", "제38조(명의변경절차)"]),   # 본문에서 부른 것은 아니다
    (3, 20, "외화예금의 사고신고 …", "기업은행 외화예금규정", ["제1장 총칙", "제37조(사고신고)"]),
    (4, 30, "다른 규정의 제37조", "기업은행 여신관리규정", ["제37조(기타)"]),
]


def test_article_exact_needs_doc_name_and_article():
    from knowledge.keyword import KeywordIndex
    index = KeywordIndex(ARTICLE_ENTRIES)
    assert index.article_exact("예금규정 제37조가 뭐야?") == [1]          # 외화예금규정은 "예금규정"보다 길게 맞지 않는다
    assert index.article_exact("예금규정 37조 뭐임") == [1]               # "제" 없이도
    assert index.article_exact("외화예금규정 제37조") == [3]              # 가장 길게 맞은 문서만
    assert index.article_exact("제37조가 뭐야?") == []                     # 문서 이름이 없으면 고르지 않는다
    assert index.article_exact("예금규정 사고신고") == []                  # 조 번호가 없으면 없다
    assert index.article_exact("예금규정 제37조", doc_ids=[20]) == []      # 볼 수 있는 문서 안에서만


def test_article_exact_is_empty_without_titles():
    from knowledge.keyword import KeywordIndex
    assert KeywordIndex(ENTRIES).article_exact("예금규정 제38조") == []   # 제목·조 경로 없이 만든 색인 (예전 모양)
