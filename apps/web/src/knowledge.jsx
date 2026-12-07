import React, { useEffect, useState } from 'react';
import { BookOpen } from 'lucide-react';
import { getLang, t, tf } from './i18n';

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
        setInitialError(`${message} ${t('목록을 다시 불러오지 못했습니다.')} ${error.message}`);
      }
    } catch (error) {
      setFeedback({ text: error.message, tone: 'error' });
    } finally {
      setBusy(false);
    }
  }

  if (initialError) return <p className="notice error" role="alert">{initialError}</p>;
  if (!docs) return <p role="status">{t('문서 목록을 불러오는 중입니다.')}</p>;

  return <section className="panel members-directory" aria-label={t('사내 문서 목록')}>
    <div className="members-toolbar">
      <p className="members-count">{t('전체')} <strong>{tf('{n}개', { n: docs.length })}</strong></p>
      <button type="button" className="quiet" disabled={busy} aria-expanded={adding} onClick={() => setAdding(value => !value)}>
        {adding ? t('등록 폼 닫기') : t('문서 추가')}
      </button>
    </div>
    {adding && <form className="knowledge-admin-form" onSubmit={event => {
      event.preventDefault();
      change('', { method: 'POST', body: new FormData(event.currentTarget) }, t('문서를 등록했습니다.'));
    }}>
      <label>{t('제목')} <input name="title" required maxLength={255} disabled={busy} /></label>
      <label>{t('분류')} <select name="category" disabled={busy}>{CATEGORIES.map(category => <option key={category} value={category}>{t(category)}</option>)}</select></label>
      <label>{t('권한 등급')} <select name="security_grade" disabled={busy}>
        {[1, 2, 3, 4, 5].map(grade => <option key={grade} value={grade}>{tf('{n}등급', { n: grade })}</option>)}
      </select></label>
      <label>{t('파일')} <input name="file" type="file" required disabled={busy} accept=".hwp,.hwpx,.pdf,.docx,.png,.jpg,.jpeg,.txt,.md" /></label>
      <p className="muted">{t('전사 문서로 등록되며, 선택한 등급 이상인 사용자가 볼 수 있습니다.')}</p>
      <button className="quiet" disabled={busy}>{busy ? t('문서 처리 중…') : t('등록')}</button>
    </form>}
    {feedback && <p role="status" className={`notice ${feedback.tone}`}>{feedback.text}</p>}
    {docs.length ? <div className="members-table">
      <table aria-label={t('관리 문서')}>
        <thead><tr><th scope="col">{t('문서')}</th><th scope="col">{t('공개 범위')}</th><th scope="col">{t('상태')}</th><th scope="col">{getLang() === 'en' ? 'Actions' : '관리'}</th></tr></thead>
        <tbody>{docs.map(doc => {
          const active = doc.status === 'active';
          return <tr key={doc.doc_id}>
            <th scope="row">{doc.title}<small className="knowledge-admin-meta">{t(doc.category)}{doc.file_name && ` · ${doc.file_name}`}</small></th>
            <td>{doc.scope === 'company' ? t('전사') : t('부서')} · {tf('{n}등급', { n: doc.security_grade })}</td>
            <td>{!active ? t('비활성') : doc.ready ? t('활성') : t('색인 없음')}</td>
            <td><div className="knowledge-admin-actions">
              <button type="button" className="quiet" disabled={busy} onClick={() => {
                if (!window.confirm(tf('‘{title}’ 문서를 정말 삭제할까요?\n삭제하면 사용자 목록과 에이전트 검색에서 제외됩니다.', { title: doc.title }))) return;
                change(`/${doc.doc_id}`, { method: 'DELETE' }, t('문서를 삭제했습니다.'));
              }}>{t('삭제')}</button>
            </div></td>
          </tr>;
        })}</tbody>
      </table>
    </div> : <p className="members-count knowledge-admin-form">{t('등록된 문서가 없습니다.')}</p>}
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

  if (state.loading) return <p className="muted">{t('불러오는 중…')}</p>;
  if (!state.enabled) return <p className="muted">{t('팀 DB 문서를 쓰지 않는 설정입니다 (.env 의 DOC_STORE=db 로 켜면 보입니다).')}</p>;
  if (!state.docs.length) return <p className="muted">{t('볼 수 있는 전사 문서가 없습니다.')}</p>;

  const total = state.docs.reduce((sum, doc) => sum + doc.chunks, 0);
  return <>
    <p className="muted">{tf('전사 공개 문서 {docs}개 · 검색 조각 {chunks}개', { docs: state.docs.length, chunks: total.toLocaleString() })}</p>
    <ul className="doc-grid">{state.docs.map(doc => <li className="panel doc-card" key={doc.doc_id}>
      <span className="hero-icon small"><BookOpen size={20} aria-hidden="true" /></span>
      <div className="doc-body">
        <h2 title={doc.title}>{doc.title}</h2>
        <p className="doc-tags"><span className="badge dept">{t(doc.category)}</span><span className="badge company">{t('전사 공개')}</span></p>
        <p className="doc-file" title={doc.file_name}>{doc.file_name}</p>
        <p className="doc-meta"><span>{tf('조각 {n}개', { n: doc.chunks.toLocaleString() })}</span><span>{tf('등록 {date}', { date: formatDate(doc.registered_at) })}</span></p>
      </div>
    </li>)}</ul>
  </>;
}
