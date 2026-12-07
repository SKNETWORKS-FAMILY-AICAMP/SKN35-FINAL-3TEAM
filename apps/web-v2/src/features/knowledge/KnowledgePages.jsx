// 사내 문서 (에이전트가 검색해서 답할 수 있는 문서). '내 문서'(에이전트가 만든 PDF·DOCX)와는 다른 화면이다.
import React, { useEffect, useState } from 'react';
import { BookOpen, FileText, Layers, Plus, Trash2, Upload } from 'lucide-react';
import { dateOnly, number } from '../../lib/format';
import { Badge, DataTable, EmptyState, ErrorState, Field, Loading, Modal, PageHeader, SearchInput, Segmented, Spinner, Stat } from '../../ui';
import { useConfirm } from '../../ui/feedback';

const CATEGORIES = ['내규', '매뉴얼', '상품', '법령', '공문'];
const ACCEPT = '.hwp,.hwpx,.pdf,.docx,.png,.jpg,.jpeg,.txt,.md';

export function KnowledgePage({ load, notify, description }) {
  const [state, setState] = useState({ loading: true, enabled: true, docs: [] });
  const [query, setQuery] = useState('');
  const [category, setCategory] = useState('');

  useEffect(() => {
    let current = true;
    load()
      .then(data => { if (current) setState({ loading: false, enabled: data.enabled, docs: data.docs }); })
      .catch(error => { if (current) { setState({ loading: false, enabled: true, docs: [] }); notify(error.message); } });
    return () => { current = false; };
  }, [load, notify]);

  const header = <PageHeader title="사내 문서" description={description} />;
  if (state.loading) return <div className="page">{header}<Loading /></div>;
  if (!state.enabled) return <div className="page">{header}<div className="card"><EmptyState icon={BookOpen} title="팀 DB 문서를 쓰지 않는 설정입니다"
    description=".env 의 DOC_STORE=db 로 켜면 보입니다." /></div></div>;
  if (!state.docs.length) return <div className="page">{header}<div className="card"><EmptyState icon={BookOpen} title="볼 수 있는 문서가 없습니다" /></div></div>;

  const total = state.docs.reduce((sum, doc) => sum + doc.chunks, 0);
  const categories = [...new Set(state.docs.map(doc => doc.category))];
  const q = query.trim().toLowerCase();
  const visible = state.docs.filter(doc => (!category || doc.category === category) && (!q || `${doc.title} ${doc.file_name}`.toLowerCase().includes(q)));
  return <div className="page wide">
    {header}
    <div className="stat-grid three">
      <Stat icon={BookOpen} label="볼 수 있는 문서" value={`${number(state.docs.length)}개`} detail="내 권한 등급으로 열람 가능한 문서" />
      <Stat icon={Layers} label="검색 조각" value={`${number(total)}개`} detail="에이전트가 찾아 읽는 단위" tone="violet" />
      <Stat icon={FileText} label="분류" value={`${categories.length}종`} detail={categories.join(' · ')} tone="ok" />
    </div>
    <div className="toolbar">
      <SearchInput value={query} onChange={setQuery} placeholder="제목·파일 이름으로 검색" />
      <Segmented label="분류" value={category} onChange={setCategory} items={[{ key: '', label: '전체' }, ...categories.map(item => ({ key: item, label: item }))]} />
    </div>
    {visible.length ? <ul className="card-grid doc-cards">{visible.map(doc => <li className="doc-card" key={doc.doc_id}>
      <span className="tool-icon doc lg" aria-hidden="true"><BookOpen size={18} /></span>
      <div className="doc-card-body">
        <h3 title={doc.title}>{doc.title}</h3>
        <p className="doc-card-file" title={doc.file_name}>{doc.file_name}</p>
        <p className="badge-row"><Badge tone="primary">{doc.category}</Badge>{doc.security_grade && <Badge>{doc.security_grade}등급</Badge>}</p>
        <p className="doc-card-meta"><span>조각 {number(doc.chunks)}개</span><span>등록 {dateOnly(doc.registered_at)}</span></p>
      </div>
    </li>)}</ul> : <div className="card"><EmptyState compact title="조건에 맞는 문서가 없습니다" /></div>}
  </div>;
}

function AddDocument({ busy, onSubmit, onClose }) {
  return <Modal title="사내 문서 등록" width={520} busy={busy} onClose={onClose}>
    <form className="form-stack" onSubmit={event => { event.preventDefault(); onSubmit(new FormData(event.currentTarget)); }}>
      <Field label="제목" required><input name="title" required maxLength={255} disabled={busy} autoFocus /></Field>
      <div className="form-grid">
        <Field label="분류"><select name="category" disabled={busy}>{CATEGORIES.map(category => <option key={category}>{category}</option>)}</select></Field>
        <Field label="권한 등급" hint="이 등급 이상인 사용자가 볼 수 있습니다."><select name="security_grade" disabled={busy}>
          {[1, 2, 3, 4, 5].map(grade => <option key={grade} value={grade}>{grade}등급</option>)}</select></Field>
      </div>
      <Field label="파일" required hint="HWP·PDF·DOCX·이미지·텍스트. 전사 문서로 등록되고 색인을 만듭니다.">
        <input name="file" type="file" required disabled={busy} accept={ACCEPT} className="file-input" /></Field>
      <div className="btn-row end">
        <button type="button" className="btn" disabled={busy} onClick={onClose}>취소</button>
        <button className="btn btn-primary" disabled={busy}>{busy ? <Spinner size={15} /> : <Upload size={15} />}{busy ? '문서 처리 중…' : '등록'}</button>
      </div>
    </form>
  </Modal>;
}

export function AdminKnowledgePage({ request, notify, description }) {
  const confirm = useConfirm();
  const [docs, setDocs] = useState(null);
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const [adding, setAdding] = useState(false);
  const [query, setQuery] = useState('');
  const [retry, setRetry] = useState(0);

  useEffect(() => {
    let current = true;
    setError('');
    request().then(items => { if (current) setDocs(items); })
      .catch(problem => { if (current) setError(problem.message); });
    return () => { current = false; };
  }, [request, retry]);

  async function change(path, options, message) {
    setBusy(true);
    try {
      await request(path, options);
      setAdding(false);
      notify(message, 'ok');
      try { setDocs(await request()); } catch (problem) { setError(`${message} 목록을 다시 불러오지 못했습니다. ${problem.message}`); }
    } catch (problem) {
      notify(problem.message);
    } finally {
      setBusy(false);
    }
  }

  async function remove(doc) {
    if (!await confirm({ title: '문서 삭제', body: `‘${doc.title}’ 문서를 삭제할까요?\n삭제하면 사용자 목록과 에이전트 검색에서 제외됩니다.`, confirmLabel: '삭제', danger: true })) return;
    change(`/${doc.doc_id}`, { method: 'DELETE' }, '문서를 삭제했습니다.');
  }

  const q = query.trim().toLowerCase();
  const visible = (docs ?? []).filter(doc => !q || `${doc.title} ${doc.file_name ?? ''} ${doc.category}`.toLowerCase().includes(q));
  return <div className="page wide">
    <PageHeader title="사내 문서 관리" description={description}
      actions={<button type="button" className="btn btn-primary" disabled={busy || !docs} onClick={() => setAdding(true)}><Plus size={16} />문서 등록</button>} />
    {error ? <ErrorState message={error} onRetry={() => setRetry(value => value + 1)} /> : !docs ? <Loading /> : <>
      <div className="toolbar">
        <SearchInput value={query} onChange={setQuery} placeholder="제목·파일·분류로 검색" />
        <span className="spacer" /><span className="toolbar-count">전체 <strong>{docs.length}</strong>개</span>
      </div>
      <DataTable label="관리 문서" empty={docs.length ? '조건에 맞는 문서가 없습니다.' : '등록된 문서가 없습니다.'} columns={[
        { key: 'doc', title: '문서' }, { key: 'category', title: '분류', width: 100 }, { key: 'scope', title: '공개 범위', width: 140 },
        { key: 'status', title: '상태', width: 110 }, { key: 'actions', title: '', width: 80, align: 'right' }]}
        rows={visible.map(doc => {
          const active = doc.status === 'active';
          return <tr key={doc.doc_id}>
            <th scope="row">{doc.title}{doc.file_name && <span className="cell-sub">{doc.file_name}</span>}</th>
            <td>{doc.category}</td>
            <td>{doc.scope === 'company' ? '전사' : '부서'} · {doc.security_grade}등급</td>
            <td>{!active ? <Badge tone="off">비활성</Badge> : doc.ready ? <Badge tone="ok" >활성</Badge> : <Badge tone="warn">색인 없음</Badge>}</td>
            <td><div className="cell-actions"><button type="button" className="btn btn-icon btn-ghost btn-sm" disabled={busy}
              aria-label={`${doc.title} 삭제`} title="삭제" onClick={() => remove(doc)}><Trash2 size={15} /></button></div></td>
          </tr>;
        })} />
    </>}
    {adding && <AddDocument busy={busy} onClose={() => setAdding(false)}
      onSubmit={form => change('', { method: 'POST', body: form }, '문서를 등록했습니다.')} />}
  </div>;
}
