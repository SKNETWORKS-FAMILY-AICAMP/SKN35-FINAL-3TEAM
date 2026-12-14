# -*- coding: utf-8 -*-
"""일반 텍스트(.txt) → 블록 목록. 블록 모양은 hangul/hwpx.py 와 같아 같은 제목 판정·문서 만들기를 쓴다.

규칙
  - 인코딩은 router.detect_encoding 이 정한 값(UTF-8·UTF-8 BOM·CP949)으로 읽는다. 못 정하면 router 가 거부한다.
  - 빈 줄이 아닌 줄 하나 = 문단 하나. 글자는 바꾸지 않는다(앞뒤 공백만 뺌).
    줄을 이어 붙이지 않는 이유: 규정·공문 텍스트는 줄마다 조·항·호가 따로 오는 일이 많고, 이어 붙이면 제목 판정(제1조 …)이 깨진다.
    한 문장이 여러 줄로 접힌 파일은 청킹이 같은 단락 안에서 다시 모은다.
  - 표·제목 표시가 없으므로 표는 만들지 않는다. 제목은 headings.assign 이 글 모양(제1장·제1조·1. 등)으로 정한다.
"""


def read_txt(data: bytes, encoding: str) -> list[dict]:
    text = data.decode(encoding or "utf-8")
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    return [{"type": "para", "text": ln.strip(), "style_level": None} for ln in text.split("\n") if ln.strip()]
