"""첨부 등급 판단: 나눠 읽고 가장 높은 등급을 쓴다. 판단하지 못하면 막는 쪽으로."""

from __future__ import annotations

import pytest
from langchain_core.messages import AIMessage

from app.services.share_check import check_model, judge, load_config
from db.models import LOCKED_GRADE, MAX_GRADE
from core.models import ModelCatalog, ModelSpec
from tests.fakes import scripted

CONFIG = {**load_config(), "batch_chars": 100}


def answer(grade, customer="false"):
    return AIMessage(f'{{"grade": {grade}, "customer_info": {customer}, "reason": "이유{grade}"}}')


async def test_highest_grade_of_all_parts_wins():
    verdict = await judge(scripted(answer(1), answer(4), answer(2)), ["가" * 90, "나" * 90, "다" * 90], CONFIG, [])
    assert (verdict.grade, verdict.reason) == (4, "이유4")


async def test_unreadable_answer_falls_back_to_highest_grade():
    for bad in ("몰라요", '{"grade": 9, "customer_info": false}', '{"grade": true, "customer_info": false}'):
        verdict = await judge(scripted(AIMessage(bad), AIMessage(bad)), ["내용"], CONFIG, [])
        assert (verdict.grade, verdict.customer_info) == (LOCKED_GRADE, None)


async def test_customer_info_raises_grade_even_if_ai_misses_it():
    verdict = await judge(scripted(answer(1)), ["연락처 010-1234-5678"], CONFIG, [r"01[016789]-?\d{3,4}-?\d{4}"])
    assert (verdict.grade, verdict.customer_info) == (CONFIG["customer_info_min_grade"], True)


def test_external_model_is_refused():
    spec = ModelSpec(id="x", label="", model_env="", api_key_env="", external=True)
    with pytest.raises(ValueError, match="외부 모델"):
        check_model({"model_id": "x"}, ModelCatalog("x", {"x": spec}))
