# -*- coding: utf-8 -*-
"""3단계 제목 붙이기: 문서 첫 줄에서 제목을 찾아, 조각 앞에 붙인 '검색용 글'을 만든다 (RAG 재실험 2-4).

조각 글(content)은 그대로 두고, 임베딩·리랭커에 넣는 글만 "제목\\n조각" 으로 한다.
"""
from __future__ import annotations

import html
import re


def title_of(text: str) -> str:
    """마크다운 글에서 처음 나오는 제목다운 줄 (태그·마크다운 기호를 지우고 4글자 이상, 숫자만인 줄·'그림' 줄은 건너뜀)."""
    for ln in text.splitlines():
        t = re.sub(r"<[^>]{0,200}>", " ", html.unescape(ln))
        t = re.sub(r"[#*|>\[\]_`]", " ", t)
        t = re.sub(r"\s+", " ", t).strip()
        if len(t) >= 4 and not re.fullmatch(r"[\d\s.,:/~-]+", t) and not t.startswith("그림"):
            return t[:60]
    return ""


def search_text(title: str, content: str) -> str:
    return f"{title}\n{content}" if title else content
