"""목차 점선(리더) 지우기 — PDF·이미지 후처리 마지막 단계 (12-11).

왜: 한글·워드의 목차는 "제목 <탭 리더> 쪽번호" 인데, PDF 로 찍으면 탭 리더가 '·······' 같은 점 글자로 남는다.
    Docling 은 이 점들을 글자로 그대로 내보내서 본문에 원문에 없는 글자가 수천 개 생긴다
    (v6 개발셋 k250315.pdf: 남는 글자 4,890개 중 4,885개가 '·', 글자 정밀도 0.883).
어떻게: 리더 글자(· . … ‥ ․ ∙ ㆍ •)가 공백을 끼고 4개 이상 이어진 덩어리를 탭 하나로 바꾼다.
    → "1. 가구특성 ········ 3" 이 원문(한글 파일)과 같은 "1. 가구특성\t3" 이 된다.
    3개 이하(말줄임 "...")·숫자 사이 점("1.2.3")은 건드리지 않는다.
    점만 있던 조각(가려진 주민번호 칸 "...........")은 빈 글이 된다.
청커(chunkers/structure.py LEADER)는 점선 대신 탭+쪽번호 줄도 목차 줄로 본다.
"""
from __future__ import annotations

import re

LEADER_RUN = re.compile(r"[ \t]*(?:[·.…‥․∙ㆍ•][ \t]*){4,}")


def strip_leaders_text(text: str) -> str:
    """리더 덩어리 → 탭 하나. 줄 끝에 남은 탭(쪽번호 없는 경우)은 지운다."""
    out = LEADER_RUN.sub("\t", text)
    return "\n".join(line.rstrip("\t") for line in out.split("\n")) if out != text else text


def strip_leaders(doc) -> dict:
    """doc.texts 의 글(text·orig)과 표 칸 글에서 리더를 지운다. 바뀐 조각·칸 수와 지운 글자 수를 돌려준다.
    표 칸도 보는 이유: 목차가 표로 잡히는 일이 흔하다 (k250315.pdf 는 점선 164줄이 모두 표 칸 안)."""
    items, cells, removed = 0, 0, 0
    for tb in getattr(doc, "tables", []) or []:
        for c in getattr(getattr(tb, "data", None), "table_cells", []) or []:
            s = getattr(c, "text", None)
            if s and (new := strip_leaders_text(s)) != s:
                removed += len(s) - len(new)
                c.text = new
                cells += 1
    for t in doc.texts:
        s = getattr(t, "text", None)
        if not s:
            continue
        new = strip_leaders_text(s)
        if new != s:
            removed += len(s) - len(new)
            t.text = new
            if getattr(t, "orig", None) == s:
                t.orig = new
            items += 1
    return {"items": items, "cells": cells, "chars": removed}
