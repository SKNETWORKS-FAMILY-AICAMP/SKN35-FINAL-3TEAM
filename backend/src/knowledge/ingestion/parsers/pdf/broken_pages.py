# -*- coding: utf-8 -*-
"""글자층이 깨진 쪽 → 그 쪽만 그림 쪽으로 바꿔 끼운다 (2026-12-21).

왜
  글꼴 대응표가 없는 쪽은 화면에는 글이 보여도 꺼낸 글자는 '���' 같은 값이다. 라우터가 이런 쪽을 찾지만(PdfTextLayer.ocr_plan)
  파서는 쓰지 않았다. 낱말이 있으니 글자층이 멀쩡한 쪽으로 보아 깨진 글자를 그대로 넣고 ok 로 넘겼다.
방법
  깨진 쪽의 내용만 지우고 같은 크기로 그린 그림을 넣은 PDF 바이트를 만든다 (원본 파일은 그대로).
  → 그 쪽은 낱말이 없는 쪽이 되어 뒤 단계가 스캔과 똑같이 다룬다: 모델 먼저 돌리기, OCR 다시 읽기, 못 읽으면 빠진 쪽(partial).
  깨진 글자를 읽는 단계가 여러 개(Docling, 선 표, 칸 클립, 글자 바로잡기)라, 단계마다 막는 대신 입구에서 없앤다.
  다른 쪽은 손대지 않는다.
"""
from __future__ import annotations

import io

SCALE = 300 / 72          # 그리는 해상도 300dpi


def pages_to_pictures(raw: bytes, pages: list[int]) -> bytes:
    """pages(1부터)를 그림 쪽으로 바꾼 PDF 바이트. pages 가 비면 raw 그대로."""
    if not pages:
        return raw
    import pypdfium2 as pdfium
    import pypdfium2.raw as pdfium_c

    pdf = pdfium.PdfDocument(raw)
    try:
        for p in pages:
            page = pdf[p - 1]
            width, height = page.get_size()                    # 회전까지 적용한, 보이는 크기
            bitmap = page.render(scale=SCALE)
            for obj in list(page.get_objects(max_depth=1)):
                page.remove_obj(obj)
            for i in reversed(range(pdfium_c.FPDFPage_GetAnnotCount(page))):    # 주석은 위 그림에 이미 그려져 있다
                pdfium_c.FPDFPage_RemoveAnnot(page, i)
            page.set_rotation(0)                               # 그림은 이미 돌아간 모습이다
            page.set_mediabox(0, 0, width, height)
            page.set_cropbox(0, 0, width, height)
            image = pdfium.PdfImage.new(pdf)
            image.set_bitmap(bitmap)
            image.set_matrix(pdfium.PdfMatrix().scale(width, height))
            page.insert_obj(image)
            page.gen_content()
            page.close()
        out = io.BytesIO()
        pdf.save(out)
        return out.getvalue()
    finally:
        pdf.close()
