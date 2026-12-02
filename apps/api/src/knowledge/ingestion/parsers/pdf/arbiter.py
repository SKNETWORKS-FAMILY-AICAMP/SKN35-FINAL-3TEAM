# -*- coding: utf-8 -*-
"""③ 고르기 층: 근거 순위로 표 자리마다 후보 하나를 고른다 (설계: 파서 구조 정리 4b단계, 2026-12-01).

원칙 — 근거 순위 (candidates.RANK)
  1 칸 클립 (원본 칸 경계) > 2 엄격 선 격자·규칙선 (그려진 선) > 3 늘려 만들기·가상 테두리 (선 + 추정) > 4 모델 (+병합 되살리기)
  근거가 약하면 바꾸지 않는다: 각 후보는 자기 안전장치(글자 보존·자리 밖 글자·트인 표 등 — line_choice / clip_choice /
  _insert_unpaired / rule_tables)를 통과해야 고를 수 있다. 통과한 후보 중 순위가 가장 높은 것을 쓴다.

예전과 다른 점 (순서 의존 없앰)
  - 예전: 선 격자 → 규칙선 → 칸 클립 혼합 → (한컴만) 늘려 만들기 대비책 순서로 단계마다 문서를 바로 고쳤다. 그래서
    한컴 PDF 는 가상 테두리·늘려 만들기를 꺼야 했고(먼저 바꾸면 혼합이 흔들림), C 대비책을 뒤에 한 번 더 불렀다.
  - 지금: 모든 모델 표 자리의 결정을 '원래 문서 상태'에서 먼저 내리고, 그다음 반영 층(apply.py)으로 한 번에 고친다.
    한컴 여부와 상관없이 같은 순위표를 쓴다 → relaxed · fallback · protected 같은 예외 스위치가 필요 없다.

순서
  1) 자리 = 지금 문서의 모델 표(한 쪽짜리). 자리마다
       선 격자 후보 고르기 (line_choice: 엄격 → 안 되면 늘려 만들기, 가상 테두리 포함)
       칸 클립 짝 고르기   (clip_choice: 문서 순서대로, 흡수한 이웃 자리는 건너뜀.
                            짝은 1:1, N:1 흡수(여러 쪽 후보 하나 ↔ 이웃 쪽 자리 여럿), 1:N 나눔(자리 하나 ↔ 쌓인 후보 여럿))
     → 칸 클립이 통과하면 칸 클립, 아니면 선 격자, 아니면 모델 그대로.
     칸 클립이 이웃 쪽 표를 흡수할 때 '선 격자가 고른 자리'(엄격·가상 테두리 아님)는 흡수하지 않는다 — 원본에서 따로인 표를 잇지 않게.
  2) 반영: 자리별로 바꾸기 → (선 격자면) 자리 안 중복 글 지우기·예전 자리 밖 낱말 되살리기 → 흡수한 표·문단 지우기.
  3) 모델 표가 없는 자리 넣기: 칸 클립(순위 1) 먼저, 그다음 규칙선(순위 2). 이미 표가 있는 자리는 건너뛴다.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from docling_core.types.doc import DoclingDocument, TableItem

from knowledge.ingestion.parsers.pdf import apply
from knowledge.ingestion.parsers.pdf.clip_select import KordocLog, _insert_unpaired, apply_clip, clip_choice
from knowledge.ingestion.parsers.pdf.line_tables import GREEDY, OPEN_EDGES, LineCandidates, LineTableLog, line_choice
from knowledge.ingestion.parsers.pdf.thresholds import DUP_CHARS as LINE_DUP_CHARS, DUP_INSIDE
from knowledge.ingestion.parsers.pdf.rule_tables import apply_rule_tables


@dataclass
class ArbiterLog:
    slots: list = field(default_factory=list)      # 자리마다 {page, ref, model, line, clip, chose}


def arrange_tables(doc: DoclingDocument, lines: dict, words: dict, clip_cands: list, tag) -> dict:
    """표 층 고르기·반영. tag(obj, **kw) 로 표마다 '만든 방법'을 붙인다. 반환: log 조각들 (line_tables · clip_tables ·
    rule_tables · arbiter)."""
    alog, llog, clog = ArbiterLog(), LineTableLog(), KordocLog()
    lc = LineCandidates(lines, words)
    slots = [t for t, _ in doc.iterate_items() if isinstance(t, TableItem) and len(t.prov) == 1]
    tables = [t for t, _ in doc.iterate_items() if isinstance(t, TableItem) and t.prov]

    # ---- 1) 결정 (문서를 고치지 않는다) ----------------------------------------------------------------
    line_ch: dict[int, dict] = {}
    for t in slots:
        p = t.prov[0]
        ws = words.get(p.page_no)
        if lines.get(p.page_no) is None or not ws:
            continue
        ch, why = line_choice(doc, t, lc.get(p.page_no, OPEN_EDGES), ws, strict_ok=True, greedy_ok=GREEDY)
        if ch is not None:
            line_ch[id(t)] = ch
        elif why:
            llog.skipped.append({"page": p.page_no, "why": why})
    # 칸 클립이 흡수하면 안 되는 자리: 선 격자(엄격, 가상 테두리 아님)가 고른 자리 — 원본에서 따로인 표를 잇지 않게
    keep_apart = {t.self_ref for t in slots if id(t) in line_ch
                  and not line_ch[id(t)]["greedy"] and not line_ch[id(t)]["virtual_edges"]}
    used: set = set()
    absorbed: set = set()
    clip_ch: dict[int, dict] = {}
    for t in tables:
        if t.self_ref in absorbed:
            continue
        ch = clip_choice(doc, t, clip_cands, used, tables, words, absorbed, keep_apart, None, trusted=True)
        if ch.get("j") is not None:
            used.add(ch["j"])
        used |= set(ch.get("split") or [])
        if ch.get("why"):
            clog.kept.append({**ch["info"], "why": ch["why"]})
            continue
        clip_ch[id(t)] = ch
        absorbed |= {o.self_ref for o in ch["group"]}

    # ---- 2) 반영: 자리마다 순위가 가장 높은 후보 ------------------------------------------------------------
    gone_text: list = []
    for t in tables:
        if t.self_ref in absorbed:
            continue
        rec = {"page": t.prov[0].page_no, "ref": t.self_ref, "model": f"{t.data.num_rows}x{t.data.num_cols}",
               "line": None, "clip": None}
        if id(t) in line_ch:
            c = line_ch[id(t)]
            rec["line"] = ("늘려 만들기" if c["greedy"] else "엄격") + (" · 가상 테두리" if c["virtual_edges"] else "")
        if id(t) in clip_ch:
            rec["clip"] = clip_ch[id(t)]["info"].get("kordoc")
        if id(t) in clip_ch:                                    # 순위 1
            ch = clip_ch[id(t)]
            k = clip_cands[ch["j"]]
            for new_t in apply_clip(doc, t, clip_cands, ch):     # 나눔(1:N)이면 자리 뒤에 새로 넣은 표들
                clog.items.append(new_t)
                tag(new_t, source="칸 클립")
            # 선 격자 후보도 있는 자리면 그 자리 글 정리를 선 격자 상자 기준으로 한다 — 예전 순서(선 격자가 먼저 바꾸고 칸 클립이 덮음)가
            # 하던 일과 같게. 선 격자 후보가 없으면 정리하지 않는다(예전에도 안 했다).
            #  · 자리 안 중복 글 지우기: 안 하면 칸 클립이 이긴 자리에 글이 두 번 남는다(4b 측정: 식약처 의료기기 p14 정밀도 0.998 → 0.967)
            #  · 모델 표 상자 안·선 격자 상자 밖 낱말 되살리기: 안 하면 표 머리 줄이 사라진다 — 칸 클립 표에 머리 행이 빠질 수 있다
            #    (v5 재사용: 금융위 가계대출 p6 17x3 → 16x5, "추진 과제 조치사항 추진 현황" 줄, 재현율 0.998 → 0.995)
            #  · 나눔(1:N)이면 중복 글 지우기는 나눈 표마다 이미 했다(apply_clip). 되살리기의 '새 표 자리'는 나눈 표들을 감싼 상자 —
            #    선 격자 상자를 쓰면 나눈 다른 표에 이미 든 낱말을 글로 다시 만든다(v2 금감원 보도자료 머리 상자 '보도 … 배포 …' 줄)
            p = t.prov[0]
            if id(t) in line_ch:
                lc_ = line_ch[id(t)]
                if ch.get("split"):
                    bs = [clip_cands[j].box for j in ch["split"]]
                    hull = (min(b[0] for b in bs), min(b[1] for b in bs), max(b[2] for b in bs), max(b[3] for b in bs))
                    apply.restore_outside_words(doc, t, p.page_no, lc_["tbox"], hull, words.get(p.page_no))
                else:
                    apply.drop_duplicates(doc, t, p.page_no, lc_["gbox"], DUP_INSIDE, LINE_DUP_CHARS)
                    apply.restore_outside_words(doc, t, p.page_no, lc_["tbox"], lc_["gbox"], words.get(p.page_no))
            gone_text += ch["text_group"]
            clog.replaced.append(ch["rec"])
            clog.items.append(t)
            tag(t, source="칸 클립", extra_pages=ch["rec"].get("absorbed_pages") or [])
            rec["chose"] = "칸 클립"
        elif id(t) in line_ch:                                  # 순위 2 · 3
            ch = line_ch[id(t)]
            p = t.prov[0]
            before = f"{t.data.num_rows}x{t.data.num_cols}"
            data = ch["data"].model_copy(deep=True)            # 후보는 함께 보므로 표에는 사본
            apply.set_table(doc, t, data, ch["gbox"])
            dropped = apply.drop_duplicates(doc, t, p.page_no, ch["gbox"], DUP_INSIDE, LINE_DUP_CHARS)
            restored = apply.restore_outside_words(doc, t, p.page_no, ch["tbox"], ch["gbox"], words.get(p.page_no))
            llog.items.append(t)
            llog.replaced.append({"page": p.page_no, "ref": t.self_ref, "before": before,
                                  "after": f"{data.num_rows}x{data.num_cols}", "iou": round(ch["iou"], 2),
                                  **({"virtual_edges": True} if ch["virtual_edges"] else {}),
                                  **({"greedy": True} if ch["greedy"] else {}),
                                  **({"dropped": dropped} if dropped else {}),
                                  **({"restored": restored} if restored else {})})
            tag(t, source="선 격자" + (" · 가상 테두리" if ch["virtual_edges"] else "") + (" · 늘려 만들기" if ch["greedy"] else ""))
            rec["chose"] = "선 격자 " + rec["line"]
        else:
            rec["chose"] = "모델"
        alog.slots.append(rec)
    apply.remove_items(doc, [o for o in tables if o.self_ref in absorbed] + gone_text)

    # ---- 3) 모델 표가 없는 자리 넣기: 칸 클립(1) → 규칙선(2) ---------------------------------------------
    now = [t for t, _ in doc.iterate_items() if isinstance(t, TableItem) and t.prov]
    n_before = len(clog.items)
    apply.remove_items(doc, _insert_unpaired(doc, clip_cands, used, now, words, clog))
    for obj in clog.items[n_before:]:
        tag(obj, source="칸 클립")
    rtlog = apply_rule_tables(doc, lines, words)
    for obj in rtlog.items:
        tag(obj, source="규칙선")
    return {"line_tables": {"replaced": llog.replaced, "skipped": llog.skipped},
            "rule_tables": {"added": rtlog.added, "skipped": rtlog.skipped},
            "clip_tables": {"replaced": clog.replaced, "kept": clog.kept},
            "arbiter": alog.slots}
