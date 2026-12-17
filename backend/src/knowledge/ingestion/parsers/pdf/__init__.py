# -*- coding: utf-8 -*-
"""PDF·이미지 후처리: Docling 결과(DoclingDocument)를 원본 PDF 의 선·글자·칸 클립으로 보완한다. 순서는 parsers/pipeline.py 의 _postprocess.

표 층은 네 층이다 (설계: 파서 구조 정리, 2026-12-01 — 계획_결과/파서_구조정리_설계.html)
  ① 읽기   evidence.py      선·낱말·칸 클립 그래픽·한컴 여부를 한 번만 읽는다
  ② 후보   candidates.py    표 후보 모양·근거 순위. 생성기: clip_tables.clip_candidates · line_tables.line_candidates ·
                             rule_tables.rule_candidates — 문서를 고치지 않는다
  ③ 고르기 arbiter.py       자리마다 근거 순위(칸 클립 > 선 > 선+추정 > 모델)로 고른다 — line_choice · clip_choice
                             (clip_select.py) · 기준값 thresholds.py
  ③+ 빈 자리 line_fill.py     모델이 표로 읽지 못한 자리를 선 격자로 채운다 (글자층 쪽·그림 자리·나란한 상자)
  ④ 반영   apply.py         문서를 고치는 곳 (표 넣기·바꾸기·글 지우기·되살리기). 쪽 넘김 합치기는 table_merge.py
글자 층: text_fidelity · hancom_glyphs · ocr_reread · picture_text. 도우미: pdf_lines · image_lines · pdf_graphics · words ·
boxes · split_columns · open_edges · stacked_cells · layout_frames · table_parts.
"""
