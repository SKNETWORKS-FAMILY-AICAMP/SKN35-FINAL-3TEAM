// 에이전트 문서 고정 (2026-12-03 문서 중심 권한). 만든 사람이 볼 수 있는 문서(GET /api/agent-docs)만 고정한다.
// 에이전트의 문서 검색은 고정 문서 안에서만, 필요 등급 = 고정 문서 등급 중 가장 높은 값 (서버가 다시 계산).
import React, { useState } from 'react';
import { FileText, X } from 'lucide-react';
import { DOC_SCOPE } from '../../lib/format';
import { Badge, Notice, SearchInput } from '../../ui';

export function pinnedIds(agent) {
  return agent.doc_ids ?? agent.docs?.map(doc => doc.doc_id) ?? [];
}

export function requiredGrade(docs, ids, floor = 1) {
  return Math.max(floor, 1, ...docs.filter(doc => ids.includes(doc.doc_id)).map(doc => doc.security_grade));
}

export function HiddenDocsNotice({ count }) {
  if (!count) return null;
  return <Notice tone="lock" icon={FileText}>이 에이전트의 문서 일부({count}개)는 볼 수 없습니다. 그 문서는 검색에서 빠집니다.</Notice>;
}

export function DocPicker({ docs, pinned = [], selected, onChange, hiddenCount = 0, serverGrade = 1 }) {
  const [query, setQuery] = useState('');
  const known = [...docs, ...pinned.filter(doc => !docs.some(item => item.doc_id === doc.doc_id))];
  const q = query.trim().toLowerCase();
  const visible = known.filter(doc => !q || (doc.title + ' ' + (doc.domain ?? '') + ' ' + (doc.category ?? '')).toLowerCase().includes(q));
  const chosen = known.filter(doc => selected.includes(doc.doc_id));
  const toggle = (id, on) => onChange(on ? [...selected, id] : selected.filter(item => item !== id));
  const grade = requiredGrade(known, selected, hiddenCount ? serverGrade : 1);

  return <div className="picker">
    {known.length > 6 && <div className="picker-bar">
      <SearchInput value={query} onChange={setQuery} label="문서 검색" placeholder={`문서 ${known.length}개 중 검색 (제목·직무)`} />
    </div>}
    <div className="chosen" aria-live="polite">
      <span className="chosen-count">{chosen.length || hiddenCount ? `고정 ${chosen.length + hiddenCount}개 · 필요 등급 ${grade}등급`
        : '고정 안 함 · 볼 수 있는 문서 전체에서 찾습니다'}</span>
      {chosen.map(doc => <span className="chosen-chip" key={doc.doc_id}>
        <FileText size={13} aria-hidden="true" />{doc.title}
        <button type="button" aria-label={doc.title + ' 빼기'} onClick={() => toggle(doc.doc_id, false)}><X size={12} /></button>
      </span>)}
    </div>
    {visible.length > 0 && <div className="picker-rows bordered">{visible.map(doc => {
      const on = selected.includes(doc.doc_id);
      return <label key={doc.doc_id} className={'picker-row' + (on ? ' checked' : '')}>
        <input type="checkbox" checked={on} onChange={event => toggle(doc.doc_id, event.target.checked)} />
        <span className="tool-icon doc" aria-hidden="true"><FileText size={15} /></span>
        <span className="picker-row-text"><span className="picker-row-title">{doc.title}</span></span>
        <span className="picker-row-badges"><Badge>{doc.domain ?? '공통'}</Badge><Badge>{DOC_SCOPE[doc.scope] ?? doc.scope}</Badge>
          <Badge tone={doc.security_grade > 1 ? 'warn' : ''}>{doc.security_grade}등급</Badge></span>
      </label>;
    })}</div>}
    {q && !visible.length && <p className="muted">"{query}"에 맞는 문서가 없습니다.</p>}
    {!known.length && <p className="muted">고정할 수 있는 문서가 없습니다. 문서 DB를 쓰지 않거나 볼 수 있는 문서가 없습니다.</p>}
  </div>;
}
