# -*- coding: utf-8 -*-
"""사내 문서 RAG — 2026-12-15 RAG 재실험 최종 구성 (형민 실험 기준, 수정은 나중에).

질문 하나가 답이 될 때까지 (단계마다 파일 하나)

  미리 해 두는 일 (문서를 넣을 때 한 번)
    step1_parse.py     파일 → 팀 파서(DocParser) → 마크다운 글 (+ 구조 JSON 은 doc_file 에 같이 보관)
    step2_chunk.py     글 → 구조 기준 조각 (제목·조·장·절·부칙·별표 경계, 512 토큰까지 이어 붙임, 겹침 없음)
    step3_title.py     문서 제목(첫 줄)을 찾아 조각 앞에 붙인 '검색용 글'을 만듦
    step4_embed.py     KURE-v3 로 벡터 만들기 (조각 = 'passage: ', 질문 = 'query: ', 평균 풀링 + 정규화)
    step5_store.py     doc · doc_version · doc_file · chunk 표(pgvector)에 저장

  질문이 들어올 때마다
    step6_search.py    질문 벡터 → 볼 수 있는 조각 중 가까운 10개 (권한 조건은 knowledge.retrieval 그대로)
    step7_rerank.py    KURE-Reranker-nano 로 10개를 다시 줄 세우고 위에서 8개
    step8_prompt.py    8개를 "[조각 1~8]"로 번호 붙여 질문과 함께 LLM 메시지로

  pipeline.py          위 단계를 묶은 입구: ingest_file() · retrieve() · build_messages()
  load_seed_docs.py    내규 폴더를 한 번에 넣는 명령: python -m knowledge.rag.load_seed_docs <폴더>

근거: 개발 705·시험 470 문항 실험 (리랭커 8개, 라온 생각 끔: 개발 72.0 · 시험 73.9). 기록: RAG 재실험 기록표 3-7.
청커는 팀 저장소의 knowledge.ingestion.chunkers(종원) 와 다르다 — 비교 실험 중이며, 결과에 따라 바꿀 수 있다.
"""
