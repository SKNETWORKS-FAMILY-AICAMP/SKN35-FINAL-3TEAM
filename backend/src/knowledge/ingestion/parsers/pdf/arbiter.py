# -*- coding: utf-8 -*-
"""③ 고르기 층: 근거 순위로 표 자리마다 후보 하나를 고른다 (설계: 파서 구조 정리 4b단계, 2026-12-01).

원칙 — 근거 순위 (candidates.RANK)
  1 칸 클립 (원본 칸 경계) > 2 엄격 선 격자·규칙선 (그려진 선) > 3 늘려 만들기·가상 테두리 (선 + 추정) > 4 모델
  근거가 약하면 바꾸지 않는다: 각 후보는 자기 안전장치(글자 보존·자리 밖 글자·트인 표 등 — line_choice / clip_choice /
  _insert_unpaired / rule_tables)를 통과해야 고를 수 있다. 통과한 후보 중 순위가 가장 높은 것을 쓴다.
  순위의 예외는 하나다: 선 격자가 모델 표보다 숫자를 한 칸에 더 뭉치면 모델 표를 둔다 (lumps_more).

순서
  0) 모델 표 자리 바로잡기: 하나로 읽은 나란한 두 표 나누기(split_side_tables) → 놓친 행까지 자리 넓히기(grow_slots).
  1) 결정(_decide): 모든 자리를 같은 문서 상태에서 정한다. 문서를 고치지 않는다.
       선 격자 고르기 (line_choice: 엄격 → 안 되면 늘려 만들기, 가상 테두리 포함)
       칸 클립 짝 고르기 (clip_choice: 1:1, N:1 흡수(이웃 쪽 자리 여럿), 1:N 나눔(쌓인 후보 여럿))
     칸 클립이 이웃 쪽 표를 흡수할 때 '선 격자가 고른 자리'(엄격·가상 테두리 아님)는 흡수하지 않는다 — 원본에서 따로인 표를 잇지 않게.
  2) 반영: 자리별로 바꾸고 그 자리 글을 정리한 뒤, 흡수한 표·문단을 지운다.
  3) 모델 표가 없는 자리 넣기: 칸 클립 → 규칙선 → 나란한 상자. 이미 표가 있는 자리는 건너뛴다.
"""
from __future__ import annotations

from docling_core.types.doc import DoclingDocument, TableData, TableItem

from knowledge.ingestion.parsers.pdf import apply
from knowledge.ingestion.parsers.pdf.boxes import inside, iou, item_box
from knowledge.ingestion.parsers.pdf.clip_select import KordocLog, _insert_unpaired, apply_clip, clip_choice
from knowledge.ingestion.parsers.pdf.line_fill import add_side_by_side
from knowledge.ingestion.parsers.pdf.line_tables import LineCandidates, LineTableLog, line_choice, lumps_more, put_line_table
from knowledge.ingestion.parsers.pdf.rule_tables import apply_rule_tables
from knowledge.ingestion.parsers.pdf.thresholds import DUP_CHARS, DUP_INSIDE


SIDE_HEIGHT = 0.8       # 나란한 두 표: 선 묶음 높이가 모델 표 높이의 이 비율 이상이고
SIDE_WIDTH = 0.85       # 묶음 너비의 합이 모델 표 너비의 이 비율 이상이어야 한다
GROW_EDGE = 5.0         # 모델 표와 선 묶음의 왼쪽·오른쪽·위(또는 아래) 변이 이만큼(pt) 안으로 같아야 자리를 넓힌다
GROW_CLIP_IOU = 0.95    # 넓힐 자리가 칸 클립 표와 이만큼 겹쳐야 한다


def split_side_tables(doc: DoclingDocument, lc: LineCandidates) -> list[dict]:
    """모델이 나란한 표 두 개를 한 표로 읽은 자리를 열에서 나눈다. 문서를 고친다. 반환: 기록.

    왜: 폭이 좁은 표 둘을 좌우로 놓은 쪽에서 모델은 9x7 두 개를 9x14 하나로 읽는다 (옛 시험셋 k250026 2쪽, 12-16).
    근거: 모델 표 자리를 떨어져 있는 선 묶음 둘 이상이 거의 채우고, 그 사이 빈 폭을 걸치는 칸이 하나도 없다."""
    log = []
    for t in [t for t, _ in doc.iterate_items() if isinstance(t, TableItem) and len(t.prov) == 1]:
        pg, box = t.prov[0].page_no, item_box(doc, t.prov[0])
        gs = sorted(c.box for c in lc.get(pg) if c.source == "line" and inside(c.box, box) >= 0.9
                    and c.box[3] - c.box[1] >= SIDE_HEIGHT * (box[3] - box[1]))
        if (len(gs) < 2 or any(b[0] <= a[2] for a, b in zip(gs, gs[1:]))
                or sum(g[2] - g[0] for g in gs) < SIDE_WIDTH * (box[2] - box[0])):
            continue
        H, n = doc.pages[pg].size.height, t.data.num_cols
        cells = [(c, None if c.bbox is None else c.bbox.to_top_left_origin(H)) for c in t.data.table_cells]
        cuts = [0]
        for a, b in zip(gs, gs[1:]):
            mid = (a[2] + b[0]) / 2
            ok = [k for k in range(cuts[-1] + 2, n - 1)
                  if all((c.end_col_offset_idx <= k and (bb is None or (bb.l + bb.r) / 2 < mid))
                         or (c.start_col_offset_idx >= k and (bb is None or (bb.l + bb.r) / 2 > mid)) for c, bb in cells)]
            if not ok:
                break
            cuts.append(ok[0])
        if len(cuts) < len(gs):
            continue
        cuts.append(n)
        before = f"{t.data.num_rows}x{n}"
        parts = [TableData(num_rows=t.data.num_rows, num_cols=b - a, table_cells=[
            c.model_copy(update={"start_col_offset_idx": c.start_col_offset_idx - a, "end_col_offset_idx": c.end_col_offset_idx - a})
            for c, _ in cells if a <= c.start_col_offset_idx < b]) for a, b in zip(cuts, cuts[1:])]
        for data, g in list(zip(parts, gs))[:0:-1]:
            apply.insert_table(doc, pg, g, data, t, after=True)
        apply.set_table(doc, t, parts[0], gs[0])
        log.append({"page": pg, "ref": t.self_ref, "before": before, "after": [f"{d.num_rows}x{d.num_cols}" for d in parts]})
    return log


def grow_slots(doc: DoclingDocument, lc: LineCandidates, clip_cands: list) -> list[dict]:
    """모델이 표의 아래(위) 행을 놓친 자리를 실제 표 크기로 넓힌다. 문서의 표 상자만 고친다. 반환: 기록.

    왜: 자리가 작으면 맞는 후보가 '자리 밖 글자'로 거절된다 (옛 시험셋 k250017 2쪽: 5x3 표를 모델이 4행만 읽음, 12-16).
    근거 둘이 같은 자리를 가리켜야 한다: 선 묶음과 칸 클립 표. 그 자리에 다른 모델 표가 있으면 넓히지 않는다."""
    log = []
    tables = [t for t, _ in doc.iterate_items() if isinstance(t, TableItem) and len(t.prov) == 1]
    for t in tables:
        pg, box = t.prov[0].page_no, item_box(doc, t.prov[0])
        for g in (c.box for c in lc.get(pg) if c.source == "line"):
            near = [abs(a - b) <= GROW_EDGE for a, b in zip(box, g)]
            if not (near[0] and near[2] and near[1] != near[3] and g[3] - g[1] > box[3] - box[1]):
                continue
            if not any(k.page == pg and k.box is not None and len(k.pages) <= 1 and iou(k.box, g) >= GROW_CLIP_IOU for k in clip_cands):
                continue
            if any(o is not t and o.prov[0].page_no == pg and inside(item_box(doc, o.prov[0]), g) > 0.1 for o in tables):
                continue
            apply.set_table(doc, t, t.data, g)
            log.append({"page": pg, "ref": t.self_ref, "before": [round(x) for x in box], "after": [round(x) for x in g]})
            break
    return log


def _decide(doc: DoclingDocument, tables: list, lc: LineCandidates, clip_cands: list, llog: LineTableLog, clog: KordocLog):
    """표 자리마다 쓸 후보를 정한다. 문서를 고치지 않는다.
    반환: (선 격자 선택 {id(표): …}, 칸 클립 선택 {id(표): …}, 칸 클립이 흡수할 표의 self_ref, 짝이 된 칸 클립 번호)."""
    line_ch: dict[int, dict] = {}
    for t in tables:
        pg = t.prov[0].page_no
        if len(t.prov) != 1 or not lc.get(pg):
            continue
        ch, why = line_choice(doc, t, lc.get(pg), lc.words[pg])
        if ch is not None:
            line_ch[id(t)] = ch
        elif why:
            llog.skipped.append({"page": pg, "why": why})
    # 칸 클립이 흡수하면 안 되는 자리: 선 격자(엄격, 가상 테두리 아님)가 고른 자리 — 원본에서 따로인 표를 잇지 않게
    keep_apart = {t.self_ref for t in tables if id(t) in line_ch
                  and not line_ch[id(t)]["greedy"] and not line_ch[id(t)]["virtual_edges"]}
    used: set = set()
    absorbed: set = set()
    clip_ch: dict[int, dict] = {}
    for t in tables:
        if t.self_ref in absorbed:
            continue
        ch = clip_choice(doc, t, clip_cands, used, tables, lc.words, absorbed, keep_apart, None, trusted=True)
        if ch.get("j") is not None:
            used.add(ch["j"])
        used |= set(ch.get("split") or [])
        if ch.get("why"):
            clog.kept.append({**ch["info"], "why": ch["why"]})
            continue
        clip_ch[id(t)] = ch
        absorbed |= {o.self_ref for o in ch["group"]}
    # 선 격자가 모델 표보다 숫자를 더 뭉치면 모델 표를 둔다. 칸 클립이 이긴 자리는 선 격자 상자를 글 정리에 쓰므로 그대로 둔다
    for t in tables:
        if t.self_ref in absorbed or id(t) in clip_ch or id(t) not in line_ch:
            continue
        why = lumps_more(t.data, line_ch[id(t)]["data"])
        if why:
            llog.skipped.append({"page": t.prov[0].page_no, "why": why})
            del line_ch[id(t)]
    return line_ch, clip_ch, absorbed, used


def _put_clip_table(doc: DoclingDocument, t: TableItem, ch: dict, line: dict | None, clip_cands: list, ws: list | None) -> list:
    """칸 클립을 표 t 자리에 넣고 그 자리 글을 정리한다. 반환: 나눔(1:N)이면 자리 뒤에 새로 넣은 표들.

    그 자리에 선 격자 선택(line)도 있을 때만 글을 정리한다 — 선 격자 상자가 실제 표 자리를 알려 준다.
      · 자리 안 중복 글 지우기: 안 하면 글이 두 번 남는다 (식약처 의료기기 p14 정밀도 0.998 → 0.967)
      · 모델 표 상자 안·선 격자 상자 밖 낱말 되살리기: 안 하면 표 머리 줄이 사라진다 (금융위 가계대출 p6 재현율 0.998 → 0.995)
      · 나눔이면 중복 글은 나눈 표마다 이미 지웠다(apply_clip). 되살리기의 '새 표 자리'는 나눈 표들을 감싼 상자 —
        선 격자 상자를 쓰면 나눈 다른 표에 든 낱말을 글로 다시 만든다 (v2 금감원 보도자료 머리 상자)"""
    new = list(apply_clip(doc, t, clip_cands, ch))
    if line is None:
        return new
    pg = t.prov[0].page_no
    if ch.get("split"):
        bs = [clip_cands[j].box for j in ch["split"]]
        box = (min(b[0] for b in bs), min(b[1] for b in bs), max(b[2] for b in bs), max(b[3] for b in bs))
    else:
        box = line["gbox"]
        apply.drop_duplicates(doc, t, pg, box, DUP_INSIDE, DUP_CHARS)
    apply.restore_outside_words(doc, t, pg, line["tbox"], box, ws)
    return new


def arrange_tables(doc: DoclingDocument, lc: LineCandidates, clip_cands: list, tag) -> dict:
    """표 층 고르기·반영. tag(obj, **kw) 로 표마다 '만든 방법'을 붙인다. 반환: log 조각들 (line_tables · clip_tables ·
    rule_tables · arbiter · side_split · grown · side_by_side)."""
    llog, clog, slots = LineTableLog(), KordocLog(), []        # slots: 자리마다 {page, ref, model, line, clip, chose}
    words = lc.words
    # ---- 0) 모델 표 자리 바로잡기
    side_split, grown = split_side_tables(doc, lc), grow_slots(doc, lc, clip_cands)
    tables = [t for t, _ in doc.iterate_items() if isinstance(t, TableItem) and t.prov]
    # ---- 1) 결정
    line_ch, clip_ch, absorbed, used = _decide(doc, tables, lc, clip_cands, llog, clog)
    # ---- 2) 반영: 자리마다 순위가 가장 높은 후보
    gone_text: list = []
    for t in tables:
        if t.self_ref in absorbed:
            continue
        pg, line, clip = t.prov[0].page_no, line_ch.get(id(t)), clip_ch.get(id(t))
        rec = {"page": pg, "ref": t.self_ref, "model": f"{t.data.num_rows}x{t.data.num_cols}", "line": None, "clip": None, "chose": "모델"}
        if line is not None:
            rec["line"] = ("늘려 만들기" if line["greedy"] else "엄격") + (" · 가상 테두리" if line["virtual_edges"] else "")
        if clip is not None:                                    # 순위 1
            for new_t in _put_clip_table(doc, t, clip, line, clip_cands, words.get(pg)):
                clog.items.append(new_t)
                tag(new_t, source="칸 클립")
            apply.add_pages(t, clip["group"] + clip["text_group"])     # 지울 뒤 쪽 조각의 위치를 물려받는다
            gone_text += clip["text_group"]
            clog.replaced.append(clip["rec"])
            clog.items.append(t)
            tag(t, source="칸 클립", extra_pages=clip["rec"].get("absorbed_pages") or [])
            rec.update(clip=clip["info"].get("kordoc"), chose="칸 클립")
        elif line is not None:                                  # 순위 2 · 3
            llog.replaced.append(put_line_table(doc, t, line, words.get(pg)))
            llog.items.append(t)
            tag(t, source="선 격자" + (" · 가상 테두리" if line["virtual_edges"] else "") + (" · 늘려 만들기" if line["greedy"] else ""))
            rec["chose"] = "선 격자 " + rec["line"]
        slots.append(rec)
    apply.remove_items(doc, [o for o in tables if o.self_ref in absorbed] + gone_text)
    # ---- 3) 모델 표가 없는 자리 넣기: 칸 클립 → 규칙선 → 나란한 상자
    now = [t for t, _ in doc.iterate_items() if isinstance(t, TableItem) and t.prov]
    n_before = len(clog.items)
    apply.remove_items(doc, _insert_unpaired(doc, clip_cands, used, now, words, clog))
    for obj in clog.items[n_before:]:
        tag(obj, source="칸 클립")
    rtlog = apply_rule_tables(doc, lc.lines, words)
    for obj in rtlog.items:
        tag(obj, source="규칙선")
    boxes, made = add_side_by_side(doc, lc)
    for obj in made:
        tag(obj, source="선 격자(나란한 상자)")
    return {"line_tables": {"replaced": llog.replaced, "skipped": llog.skipped},
            "rule_tables": {"added": rtlog.added, "skipped": rtlog.skipped},
            "clip_tables": {"replaced": clog.replaced, "kept": clog.kept},
            "arbiter": slots, "side_split": side_split, "grown": grown, "side_by_side": boxes}
