// 답의 근거: 본문의 근거 번호 [1], 답 아래 근거 목록, 사내 문서 원문 보기 (NotebookLM 처럼 근거 → 원문의 그 자리)
import React, { createContext, useContext, useMemo, useState } from 'react';
import { ChevronRight, ExternalLink, FileText } from 'lucide-react';
import { locationParts } from '../../lib/events';
import { DocViewerHost, useDocViewer } from '../knowledge/DocViewer';

export { DocViewerHost };

// 이 답의 근거 (번호 → 근거). 본문의 [n] 이 여기서 근거를 찾는다
const AnswerSources = createContext(null);

export function AnswerSourcesProvider({ sources, children }) {
  const value = useMemo(() => new Map((sources ?? []).filter(source => source.n).map(source => [source.n, source])), [sources]);
  return <AnswerSources.Provider value={value}>{children}</AnswerSources.Provider>;
}

function DocPath({ location }) {
  const parts = locationParts(location);
  if (!parts.length) return null;
  return <span className="doc-path">{parts.map((part, index) => <React.Fragment key={index}>
    {index > 0 && <ChevronRight size={12} aria-hidden="true" />}<span>{part}</span>
  </React.Fragment>)}</span>;
}

// 본문의 근거 번호. 올리면 근거 조문 미리보기, 누르면 원문의 그 자리를 연다
export function CiteMark({ n, fallback }) {
  const sources = useContext(AnswerSources);
  const open = useDocViewer();
  const source = sources?.get(n);
  if (!source) return fallback ?? `[${n}]`;
  const canOpen = open && source.doc_id;
  return <span className="cite">
    <button type="button" className="cite-mark" aria-label={`근거 ${n}: ${source.title}`} disabled={!canOpen}
      onClick={() => canOpen && open(source)}>{n}</button>
    <span className="cite-pop" role="tooltip">
      <span className="cite-pop-title"><FileText size={13} aria-hidden="true" />{source.title}</span>
      <DocPath location={source.location} />
      {source.quote && <span className="cite-pop-quote">{source.quote}</span>}
      {canOpen && <span className="cite-pop-hint">눌러서 원문에서 보기</span>}
    </span>
  </span>;
}

// 답 아래 근거 목록. 근거 번호를 단 답이면 번호 순서대로 인용 원문까지, 아니면 실제로 읽은 문서만
export function EvidenceList({ items = [] }) {
  const open = useDocViewer();
  const cited = items.filter(item => item.n);
  const read = cited.length ? cited : items.filter(item => item.opened || item.previewed);
  if (!read.length) return null;
  return <section className="evidence" aria-label="근거">
    <p className="evidence-title">근거 {read.length}</p>
    <ol className="evidence-list">{read.map((item, index) => <li key={index}>
      <span className="evidence-no" aria-hidden="true">{item.n ?? index + 1}</span>
      <div className="evidence-main">
        <p className="evidence-doc"><strong>{item.title}</strong><DocPath location={item.location} />
          {item.partial && <span className="badge outline sm">일부 문단</span>}</p>
        {item.quote && <EvidenceQuote text={item.quote} />}
      </div>
      {open && item.doc_id && <button type="button" className="btn btn-sm btn-ghost evidence-open" onClick={() => open(item)}>
        원문 보기<ExternalLink size={13} aria-hidden="true" /></button>}
    </li>)}</ol>
  </section>;
}

function EvidenceQuote({ text }) {
  const [open, setOpen] = useState(false);
  const long = text.length > 180 || text.split('\n').length > 3;
  return <>
    <blockquote className={'evidence-quote' + (long && !open ? ' clamped' : '')}>{text}</blockquote>
    {long && <button type="button" className="link-button" onClick={() => setOpen(!open)}>{open ? '접기' : '더 보기'}</button>}
  </>;
}
