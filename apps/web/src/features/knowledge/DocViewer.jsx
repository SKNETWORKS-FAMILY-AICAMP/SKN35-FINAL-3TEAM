// 사내 문서 원문 보기 (채팅 답의 근거, 사내 문서 탭에서 연다).
// 서버가 권한을 확인해 준 문서를 원래 모양(장·조 제목, 문단, 표)으로 그린다. 파싱본이 없는 문서는 검색 조각 글로 보여 준다.
// 근거에서 열면 그 조항으로 스크롤해 칠하고, 인용한 줄을 따로 칠한다.
import React, { createContext, useContext, useEffect, useRef, useState } from 'react';
import { Download } from 'lucide-react';
import { api } from '../../lib/api';
import { citedLines } from '../../lib/events';
import { Drawer, Spinner } from '../../ui';

// 원문 보기 창을 여는 함수. open({ doc_id, title, chunk_id?, quote?, location? })
const DocViewerContext = createContext(null);
export const useDocViewer = () => useContext(DocViewerContext);

export function DocViewerHost({ user, children }) {
  const [source, setSource] = useState(null);
  return <DocViewerContext.Provider value={setSource}>
    {children}
    {source && <DocViewer user={user} source={source} onClose={() => setSource(null)} />}
  </DocViewerContext.Provider>;
}

const squash = text => String(text ?? '').replace(/\s+/g, ' ').trim();
const samePath = (a, b) => a.length === b.length && a.every((part, i) => part === b[i]);
// 검색 조각의 제목 경로에는 문서 제목이 빠져 있다 (블록 경로: [제목, 제1장, 제3조], 조각: [제1장, 제3조])
const inPath = (blockPath, cited) => cited.length > 0 && (samePath(blockPath, cited) || samePath(blockPath.slice(1), cited));
const ARTICLE = /^제\s*\d+\s*조/;

// 같은 제목 경로로 이어진 블록을 묶는다 (근거 조항을 한 덩어리로 칠하려고)
function groupBlocks(blocks, citedPath) {
  const groups = [];
  for (const block of blocks) {
    const cited = !!citedPath && inPath(block.path, citedPath);
    const last = groups[groups.length - 1];
    if (last && last.cited === cited && (!cited || samePath(last.path, block.path))) last.blocks.push(block);
    else groups.push({ cited, path: block.path, blocks: [block] });
  }
  return groups;
}

function Block({ block, marked, title }) {
  if (block.type === 'heading') {
    if (block.level === 0) return block.text === title ? null : <h2 className="doc-h doc-h-title">{block.text}</h2>;
    return ARTICLE.test(block.text) ? <h4 className="doc-h doc-h-article">{block.text}</h4>
      : <h3 className="doc-h doc-h-part">{block.text}</h3>;
  }
  if (block.type === 'table') return <div className="doc-table-wrap"><table className="doc-table"><tbody>
    {block.rows.map((row, r) => <tr key={r}>{row.map((cell, c) => {
      const Cell = cell.h ? 'th' : 'td';
      return <Cell key={c} rowSpan={cell.rs > 1 ? cell.rs : undefined} colSpan={cell.cs > 1 ? cell.cs : undefined}>{cell.text}</Cell>;
    })}</tr>)}
  </tbody></table></div>;
  return <p className={'doc-p' + (marked.has(squash(block.text)) ? ' marked' : '')}>{block.text}</p>;
}

function DocViewer({ user, source, onClose }) {
  const [doc, setDoc] = useState(null);
  const [error, setError] = useState('');
  const target = useRef(null);
  useEffect(() => {
    const controller = new AbortController();
    api(user, `/api/knowledge/docs/${encodeURIComponent(source.doc_id)}/view`, { signal: controller.signal })
      .then(setDoc).catch(reason => { if (reason.name !== 'AbortError') setError(reason.message); });
    return () => controller.abort();
  }, [user, source.doc_id]);
  useEffect(() => { target.current?.scrollIntoView({ block: 'start' }); }, [doc]);

  const marked = new Set([...citedLines(source.quote)].map(squash));
  const meta = doc && [doc.category, doc.revised && `${doc.revised} 개정`, doc.file_name].filter(Boolean).join(' · ');
  const citedSection = doc?.sections.find(section => section.chunk_id === String(source.chunk_id ?? ''));
  let body = null;
  if (doc?.blocks?.length) {
    const groups = groupBlocks(doc.blocks, citedSection?.heading_path);
    let first = true;
    body = <article className="doc-view">{groups.map((group, index) => {
      const blocks = group.blocks.map((block, i) => <Block key={i} block={block} marked={group.cited ? marked : new Set()} title={doc.title} />);
      if (!group.cited) return <React.Fragment key={index}>{blocks}</React.Fragment>;
      const ref = first ? target : undefined;
      first = false;
      return <section key={index} ref={ref} className="doc-view-section cited">
        <span className="doc-view-badge">답의 근거</span>{blocks}</section>;
    })}</article>;
  } else if (doc) {
    body = <article className="doc-view">{doc.sections.map((section, index) => {
      const heading = section.heading_path.slice(0, -1).join(' › ');
      const previous = index ? doc.sections[index - 1].heading_path.slice(0, -1).join(' › ') : null;
      const hit = section.chunk_id === String(source.chunk_id ?? '');
      return <React.Fragment key={section.chunk_id}>
        {heading && heading !== previous && <h3 className="doc-h doc-h-part">{heading}</h3>}
        <section ref={hit ? target : undefined} className={'doc-view-section' + (hit ? ' cited' : '')}>
          {hit && <span className="doc-view-badge">답의 근거</span>}
          {section.text.split('\n').filter(line => line.trim()).map((line, i) =>
            <p key={i} className={'doc-p' + (hit && marked.has(squash(line)) ? ' marked' : '')}>{line}</p>)}
        </section>
      </React.Fragment>;
    })}</article>;
  }
  return <Drawer width={760} title={doc?.title ?? source.title} subtitle={meta || source.location} onClose={onClose}
    footer={doc && <>
      <span className="doc-view-note">사내 문서 저장소에 등록된 원문입니다.{doc.blocks?.length ? '' : ' 볼 수 있는 문단만 보입니다.'}</span>
      {doc.has_file && <OriginalFile user={user} doc={doc} />}
    </>}>
    {error ? <p className="notice error">{error}</p> : !doc ? <p className="muted"><Spinner size={15} /> 원문을 불러오는 중입니다.</p> : body}
  </Drawer>;
}

// 원본 파일(.hwp 등) 받기. 로그인 정보가 필요해 링크 대신 받아서 저장한다
function OriginalFile({ user, doc }) {
  const [busy, setBusy] = useState(false);
  const extension = (doc.file_name.match(/\.([^.]+)$/)?.[1] ?? '').toUpperCase();
  async function download() {
    setBusy(true);
    try {
      const response = await fetch(`/api/knowledge/docs/${encodeURIComponent(doc.doc_id)}/file`, { headers: { 'X-User-Id': user } });
      if (!response.ok) throw new Error();
      const url = URL.createObjectURL(await response.blob());
      const link = Object.assign(document.createElement('a'), { href: url, download: doc.file_name });
      link.click();
      setTimeout(() => URL.revokeObjectURL(url), 1000);
    } catch { /* 버튼이 그대로 남아 다시 누를 수 있다 */ } finally { setBusy(false); }
  }
  return <button type="button" className="btn btn-sm" disabled={busy} onClick={download}>
    <Download size={14} aria-hidden="true" />원본 파일{extension && ` (${extension})`}</button>;
}
