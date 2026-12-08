"""사내 문서 원본·파싱본을 DB(doc_file, 마이그레이션 0027)에 넣고 꺼낸다.

- original: 올린 파일 바이트 그대로 (HWP·PDF …). 원문 보기의 "원본 파일 받기"가 쓴다.
- parsed:   파서 결과(ParseResult.to_dict) JSON. 원문 보기가 제목·문단·표를 원래 모양대로 그릴 때 쓴다.
같은 버전에 다시 넣으면 덮어쓴다. 권한 확인은 부르는 쪽(routers/knowledge_docs.py)이 한다.
"""
from __future__ import annotations

import hashlib
import json
from typing import Any

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from db.models import DocFile

PARSED_MIME = "application/json"


async def save_doc_file(session: AsyncSession, version_id: int, kind: str, *, file_name: str, mime_type: str,
                        content: bytes) -> None:
    values = {"doc_version_id": version_id, "kind": kind, "file_name": file_name[:255], "mime_type": mime_type[:100],
              "size_bytes": len(content), "sha256": hashlib.sha256(content).hexdigest(), "content": content}
    stmt = insert(DocFile).values(**values)
    await session.execute(stmt.on_conflict_do_update(
        index_elements=[DocFile.doc_version_id, DocFile.kind],
        set_={k: stmt.excluded[k] for k in ("file_name", "mime_type", "size_bytes", "sha256", "content")}))


async def save_doc_files(session: AsyncSession, version_id: int, *, file_name: str, mime_type: str,
                         original: bytes, parsed: dict[str, Any] | None) -> None:
    """등록할 때 원본과 파싱본을 함께 넣는다."""
    await save_doc_file(session, version_id, "original", file_name=file_name, mime_type=mime_type, content=original)
    if parsed is not None:
        await save_doc_file(session, version_id, "parsed", file_name=f"{version_id}.json", mime_type=PARSED_MIME,
                            content=json.dumps(parsed, ensure_ascii=False).encode("utf-8"))


async def load_doc_file(session: AsyncSession, version_id: int, kind: str) -> DocFile | None:
    return (await session.execute(select(DocFile).where(DocFile.doc_version_id == version_id, DocFile.kind == kind))
            ).scalar_one_or_none()


async def has_doc_file(session: AsyncSession, version_id: int, kind: str) -> bool:
    return (await session.scalar(select(DocFile.size_bytes).where(DocFile.doc_version_id == version_id,
                                                                  DocFile.kind == kind))) is not None


# ── 파싱본 → 화면 블록 ───────────────────────────────────────────
# 블록: {"type": "heading", "level": 0~, "text", "path"} · {"type": "text", "text", "path"}
#      · {"type": "table", "rows": [[{"text", "rs", "cs", "h"}]], "path"}
# path = 그 블록이 속한 제목 경로(heading_path). 답의 근거 청크와 같은 경로면 화면이 칠한다.

SKIP = {"page_header", "page_footer", "furniture"}


def _table_rows(table: dict[str, Any]) -> list[list[dict[str, Any]]]:
    rows: list[list[dict[str, Any]]] = [[] for _ in range(max(0, int(table.get("rows") or 0)))]
    for cell in sorted(table.get("cells") or [], key=lambda c: (c.get("r", 0), c.get("c", 0))):
        r = int(cell.get("r", 0))
        if 0 <= r < len(rows):
            rows[r].append({"text": str(cell.get("text") or ""), "rs": max(1, int(cell.get("rs") or 1)),
                            "cs": max(1, int(cell.get("cs") or 1)), "h": bool(cell.get("h"))})
    return [row for row in rows if row]


def view_blocks(parsed: dict[str, Any]) -> list[dict[str, Any]]:
    blocks: list[dict[str, Any]] = []
    for el in parsed.get("elements") or []:
        kind = el.get("type")
        path = [str(p) for p in el.get("heading_path") or []]
        if kind in SKIP:
            continue
        if kind == "table" and el.get("table"):
            rows = _table_rows(el["table"])
            if any(cell["text"].strip() for row in rows for cell in row):
                blocks.append({"type": "table", "rows": rows, "path": path})
            continue
        text = str(el.get("text") or "").strip()
        marker = str(el.get("marker") or "").strip()
        if marker and not text.startswith(marker):
            text = f"{marker} {text}".strip()
        if not text:
            continue
        if kind in ("title", "section_header"):
            blocks.append({"type": "heading", "level": 0 if kind == "title" else max(1, len(path) - 1),
                           "text": text, "path": path})
        else:
            blocks.append({"type": "text", "text": text, "path": path})
    return blocks
