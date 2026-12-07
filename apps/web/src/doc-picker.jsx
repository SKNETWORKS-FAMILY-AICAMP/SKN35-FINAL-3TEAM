// 에이전트 문서 고정 (2026-12-03 문서 중심 권한).
// 만든 사람은 자기가 볼 수 있는 문서(GET /api/agent-docs)만 고정한다. 에이전트의 문서 검색은 고정 문서 안에서만 하고,
// 필요 등급 = 고정 문서 등급 중 가장 높은 값 (서버가 다시 계산한다). 쓰는 사람이 못 보는 고정 문서는 검색에서 빠진다.
import React, { useState } from 'react';
import { FileText, Search, X } from 'lucide-react';
import { t, tf } from './i18n';

const SCOPE = { company: '전사', dept: '부서', job: '직무' };

export function pinnedIds(agent) {
  return agent.doc_ids ?? agent.docs?.map(doc => doc.doc_id) ?? [];
}

export function requiredGrade(docs, ids, floor = 1) {
  return Math.max(floor, 1, ...docs.filter(doc => ids.includes(doc.doc_id)).map(doc => doc.security_grade));
}

export function HiddenDocsNotice({ count }) {
  if (!count) return null;
  return <p className="notice lock" role="status"><FileText size={15} />
    {tf('이 에이전트의 문서 일부({count}개)는 볼 수 없습니다. 그 문서는 검색에서 빠집니다.', { count })}</p>;
}

export function DocPicker({ docs, pinned = [], selected, onChange, hiddenCount = 0, serverGrade = 1, Badge }) {
  const [query, setQuery] = useState('');
  // 고를 수 있는 문서 + 이미 고정된 문서 (목록을 못 받아도 고정된 것은 보이게)
  const known = [...docs, ...pinned.filter(doc => !docs.some(item => item.doc_id === doc.doc_id))];
  const q = query.trim().toLowerCase();
  const visible = known.filter(doc => !q || (doc.title + ' ' + (doc.domain ?? '') + ' ' + (doc.category ?? '')).toLowerCase().includes(q));
  const chosen = known.filter(doc => selected.includes(doc.doc_id));
  const toggle = (id, on) => onChange(on ? [...selected, id] : selected.filter(item => item !== id));
  const grade = requiredGrade(known, selected, hiddenCount ? serverGrade : 1);

  return <div className="tool-picker doc-picker">
    <div className="picker-bar">
      <label className="search"><Search size={16} /><input aria-label={t('문서 검색')} placeholder={tf('문서 {n}개 중 검색 (제목·직무)', { n: known.length })}
        value={query} onChange={event => setQuery(event.target.value)} />
        {query && <button type="button" className="icon" aria-label={t('검색어 지우기')} onClick={() => setQuery('')}><X size={14} /></button>}</label>
    </div>
    <div className="chosen" aria-live="polite">
      <span className="muted">{chosen.length || hiddenCount ? tf('고정 {n}개 · 필요 등급 {grade}등급', { n: chosen.length + hiddenCount, grade })
        : t('고정 안 함 · 볼 수 있는 문서 전체에서 찾습니다')}</span>
      {chosen.map(doc => <span className="chosen-chip" key={doc.doc_id}>
        <FileText size={13} />{doc.title}
        <button type="button" aria-label={tf('{name} 빼기', { name: doc.title })} onClick={() => toggle(doc.doc_id, false)}><X size={12} /></button>
      </span>)}
    </div>
    {visible.length > 0 && <div className="tool-row doc-row">{visible.map(doc => {
      const on = selected.includes(doc.doc_id);
      return <label key={doc.doc_id} className={'tool ' + (on ? 'checked' : '')}>
        <input type="checkbox" checked={on} onChange={event => toggle(doc.doc_id, event.target.checked)} />
        <FileText size={16} />
        <span className="tool-text"><span className="tool-title">{doc.title}</span>
          <span className="tool-badges"><Badge>{doc.domain ?? t('공통')}</Badge><Badge>{SCOPE[doc.scope] ? t(SCOPE[doc.scope]) : doc.scope}</Badge>
            <Badge tone={doc.security_grade > 1 ? 'wait' : ''}>{tf('{n}등급', { n: doc.security_grade })}</Badge></span></span>
      </label>;
    })}</div>}
    {q && !visible.length && <p className="muted">{tf('"{query}"에 맞는 문서가 없습니다.', { query })}</p>}
    {!known.length && <p className="muted">{t('고정할 수 있는 문서가 없습니다. 문서 DB를 쓰지 않거나 볼 수 있는 문서가 없습니다.')}</p>}
  </div>;
}
