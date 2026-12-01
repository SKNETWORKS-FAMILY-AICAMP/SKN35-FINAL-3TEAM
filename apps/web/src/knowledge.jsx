import React, { useEffect, useState } from 'react';
import { BookOpen } from 'lucide-react';

// 사내 문서 목록 (서버 /api/knowledge/docs). 에이전트가 검색해서 답할 수 있는 문서가 무엇인지 보여 준다.
// 1단계: 전사 공개 문서만. 부서 전용 문서·문서 올리기·에이전트별 문서 연결은 아직 없다.
// '내 문서'(에이전트가 만든 PDF·DOCX) 와는 다른 화면이다.
export const KnowledgeIcon = BookOpen;

const CATEGORIES = ['내규', '매뉴얼', '상품', '법령', '공문'];

export function AdminKnowledgePage({ request }) {
  const [docs, setDocs] = useState(null);
  const [initialError, setInitialError] = useState('');
  const [feedback, setFeedback] = useState(null);
  const [busy, setBusy] = useState(false);
  const [adding, setAdding] = useState(false);

  useEffect(() => {
    let current = true;
    request().then(items => { if (current) setDocs(items); })
      .catch(error => { if (current) setInitialError(error.message); });
    return () => { current = false; };
  }, [request]);

  async function change(path, options, message) {
    setBusy(true);
    setFeedback(null);
    try {
      await request(path, options);
      setAdding(false);
      try {
        setDocs(await request());
        setFeedback({ text: message, tone: 'ok' });
      } catch (error) {
        setInitialError(`${message} 목록을 다시 불러오지 못했습니다. ${error.message}`);
      }
    } catch (error) {
      setFeedback({ text: error.message, tone: 'error' });
    } finally {
      setBusy(false);
    }
  }

  if (initialError) return <p className="notice error" role="alert">{initialError}</p>;
  if (!docs) return <p role="status">문서 목록을 불러오는 중입니다.</p>;

  return <section className="panel members-directory" aria-label="사내 문서 목록">
    <div className="members-toolbar">
      <p className="members-count">전체 <strong>{docs.length}개</strong></p>
      <button type="button" className="quiet" disabled={busy} aria-expanded={adding} onClick={() => setAdding(value => !value)}>
        {adding ? '등록 폼 닫기' : '문서 추가'}
      </button>
    </div>
    {adding && <form className="knowledge-admin-form" onSubmit={event => {
      event.preventDefault();
      change('', { method: 'POST', body: new FormData(event.currentTarget) }, '문서를 등록했습니다.');
    }}>
      <label>제목 <input name="title" required maxLength={255} disabled={busy} /></label>
      <label>분류 <select name="category" disabled={busy}>{CATEGORIES.map(category => <option key={category}>{category}</option>)}</select></label>
      <label>권한 등급 <select name="security_grade" disabled={busy}>
        {[1, 2, 3, 4, 5].map(grade => <option key={grade} value={grade}>{grade}등급</option>)}
      </select></label>
      <label>파일 <input name="file" type="file" required disabled={busy} accept=".hwp,.hwpx,.pdf,.docx,.png,.jpg,.jpeg,.txt,.md" /></label>
      <p className="muted">전사 문서로 등록되며, 선택한 등급 이상인 사용자가 볼 수 있습니다.</p>
      <button className="quiet" disabled={busy}>{busy ? '문서 처리 중…' : '등록'}</button>
    </form>}
    {feedback && <p role="status" className={`notice ${feedback.tone}`}>{feedback.text}</p>}
    {docs.length ? <div className="members-table">
      <table aria-label="관리 문서">
        <thead><tr><th scope="col">문서</th><th scope="col">공개 범위</th><th scope="col">상태</th><th scope="col">관리</th></tr></thead>
        <tbody>{docs.map(doc => {
          const active = doc.status === 'active';
          return <tr key={doc.doc_id}>
            <th scope="row">{doc.title}<small className="knowledge-admin-meta">{doc.category}{doc.file_name && ` · ${doc.file_name}`}</small></th>
            <td>{doc.scope === 'company' ? '전사' : '부서'} · {doc.security_grade}등급</td>
            <td>{!active ? '비활성' : doc.ready ? '활성' : '색인 없음'}</td>
            <td><div className="knowledge-admin-actions">
              <button type="button" className="quiet" disabled={busy} onClick={() => {
                if (!window.confirm(`‘${doc.title}’ 문서를 정말 삭제할까요?\n삭제하면 사용자 목록과 에이전트 검색에서 제외됩니다.`)) return;
                change(`/${doc.doc_id}`, { method: 'DELETE' }, '문서를 삭제했습니다.');
              }}>삭제</button>
            </div></td>
          </tr>;
        })}</tbody>
      </table>
    </div> : <p className="members-count knowledge-admin-form">등록된 문서가 없습니다.</p>}
  </section>;
}

function formatDate(value) {
  const d = new Date(value);
  return Number.isNaN(d.getTime()) ? '-' : `${d.getFullYear()}.${String(d.getMonth() + 1).padStart(2, '0')}.${String(d.getDate()).padStart(2, '0')}`;
}

export function KnowledgePage({ load, notify }) {
  const [state, setState] = useState({ loading: true, enabled: true, docs: [] });

  useEffect(() => {
    let current = true;
    load()
      .then(data => { if (current) setState({ loading: false, enabled: data.enabled, docs: data.docs }); })
      .catch(error => { if (current) { setState({ loading: false, enabled: true, docs: [] }); notify(error.message); } });
    return () => { current = false; };
  }, [load, notify]);

  if (state.loading) return <p className="muted">불러오는 중…</p>;
  if (!state.enabled) return <p className="muted">팀 DB 문서를 쓰지 않는 설정입니다 (.env 의 DOC_STORE=db 로 켜면 보입니다).</p>;
  if (!state.docs.length) return <p className="muted">볼 수 있는 전사 문서가 없습니다.</p>;

  const total = state.docs.reduce((sum, doc) => sum + doc.chunks, 0);
  return <>
    <p className="muted">전사 공개 문서 {state.docs.length}개 · 검색 조각 {total.toLocaleString()}개</p>
    <ul className="doc-grid">{state.docs.map(doc => <li className="panel doc-card" key={doc.doc_id}>
      <span className="hero-icon small"><BookOpen size={20} aria-hidden="true" /></span>
      <div className="doc-body">
        <h2 title={doc.title}>{doc.title}</h2>
        <p className="doc-tags"><span className="badge dept">{doc.category}</span><span className="badge company">전사 공개</span></p>
        <p className="doc-file" title={doc.file_name}>{doc.file_name}</p>
        <p className="doc-meta"><span>조각 {doc.chunks.toLocaleString()}개</span><span>등록 {formatDate(doc.registered_at)}</span></p>
      </div>
    </li>)}</ul>
  </>;
}
