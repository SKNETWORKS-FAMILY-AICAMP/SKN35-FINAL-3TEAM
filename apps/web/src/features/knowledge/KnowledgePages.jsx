// 사내 문서 (에이전트가 검색해서 답할 수 있는 문서). '내 문서'(에이전트가 만든 PDF·DOCX)와는 다른 화면이다.
import React, { useEffect, useRef, useState } from 'react';
import { BookOpen, CircleAlert, CircleCheck, FileText, Layers, Plus, Trash2, Upload } from 'lucide-react';
import { DocViewerHost, useDocViewer } from './DocViewer';
import { dateOnly, DOC_SCOPE, number } from '../../lib/format';
import { Badge, DataTable, EmptyState, ErrorState, Field, Loading, Modal, Notice, PageHeader, SearchInput, Segmented, Spinner, Stat } from '../../ui';
import { useConfirm } from '../../ui/feedback';

const CATEGORIES = ['내규', '매뉴얼', '상품', '법령', '공문'];
const ACCEPT = '.hwp,.hwpx,.pdf,.docx,.png,.jpg,.jpeg,.txt,.md';

// 사용자 화면: 볼 수 있는 사내 문서 목록. 카드를 누르면 원문 보기 창이 열린다
export function KnowledgePage({ user, ...props }) {
  return <DocViewerHost user={user}><KnowledgeList {...props} /></DocViewerHost>;
}

function KnowledgeList({ load, notify, description }) {
  const openDoc = useDocViewer();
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
    {visible.length ? <ul className="card-grid doc-cards">{visible.map(doc => <li className="doc-card clickable" key={doc.doc_id}>
      <span className="tool-icon doc lg" aria-hidden="true"><BookOpen size={18} /></span>
      <div className="doc-card-body">
        <h3 title={doc.title}><button type="button" className="doc-card-open" onClick={() => openDoc({ doc_id: doc.doc_id, title: doc.title })}>
          {doc.title}</button></h3>
        <p className="doc-card-file" title={doc.file_name}>{doc.file_name}</p>
        <p className="badge-row"><Badge tone="primary">{doc.category}</Badge>{doc.security_grade && <Badge>{doc.security_grade}등급</Badge>}</p>
        <p className="doc-card-meta"><span>조각 {number(doc.chunks)}개</span><span>등록 {dateOnly(doc.registered_at)}</span></p>
      </div>
    </li>)}</ul> : <div className="card"><EmptyState compact title="조건에 맞는 문서가 없습니다" /></div>}
  </div>;
}

const KB = 1024;
const fileSize = bytes => bytes >= KB * KB ? `${(bytes / KB / KB).toFixed(1)}MB` : `${Math.max(1, Math.round(bytes / KB))}KB`;
const STATUS = {
  ready: { label: '검색 가능', tone: 'ok', hint: '에이전트가 이 문서를 찾아 읽을 수 있습니다.' },
  pending: { label: '색인 없음', tone: 'warn', hint: '색인을 만들지 못했거나 아직 처리 중입니다. 다시 등록해 주세요.' },
  off: { label: '비활성', tone: 'off', hint: '사용자 목록과 에이전트 검색에서 빠져 있습니다.' },
};
const docStatus = doc => doc.status !== 'active' ? 'off' : doc.ready ? 'ready' : 'pending';

// 파일 확장자를 작은 꼬리표로
function FileKind({ name }) {
  const ext = (name ?? '').split('.').pop().toLowerCase();
  const kind = { hwp: 'HWP', hwpx: 'HWP', pdf: 'PDF', docx: 'DOC', png: 'IMG', jpg: 'IMG', jpeg: 'IMG', txt: 'TXT', md: 'MD' }[ext] ?? 'FILE';
  return <span className={`file-kind file-kind-${kind.toLowerCase()}`} aria-hidden="true"><FileText size={15} /><small>{kind}</small></span>;
}

function AddDocument({ busy, onSubmit, onClose }) {
  const [file, setFile] = useState(null);
  const [title, setTitle] = useState('');
  const [over, setOver] = useState(false);
  const input = useRef(null);
  function pick(next) {
    if (!next) return;
    setFile(next);
    if (!title.trim()) setTitle(next.name.replace(/\.[^.]+$/, '').replace(/_\d{4}-\d{2}-\d{2}$/, ''));
  }
  function submit(event) {
    event.preventDefault();
    if (!file) return;
    const form = new FormData(event.currentTarget);
    form.set('file', file);
    onSubmit(form);
  }
  return <Modal title="사내 문서 등록" width={540} busy={busy} onClose={onClose}>
    <form className="form-stack" onSubmit={submit}>
      <div className={'dropzone' + (over ? ' over' : '') + (file ? ' has-file' : '')}
        onDragOver={event => { event.preventDefault(); setOver(true); }} onDragLeave={() => setOver(false)}
        onDrop={event => { event.preventDefault(); setOver(false); pick(event.dataTransfer.files?.[0]); }}>
        <input ref={input} type="file" accept={ACCEPT} disabled={busy} className="sr-only" id="doc-file"
          onChange={event => pick(event.target.files?.[0])} />
        {file ? <div className="dropzone-file">
          <FileKind name={file.name} />
          <span><strong title={file.name}>{file.name}</strong><small>{fileSize(file.size)}</small></span>
          <button type="button" className="btn btn-sm btn-ghost" disabled={busy} onClick={() => input.current?.click()}>다른 파일</button>
        </div> : <label htmlFor="doc-file" className="dropzone-empty">
          <span className="dropzone-icon" aria-hidden="true"><Upload size={20} /></span>
          <strong>파일을 끌어다 놓거나 눌러서 고르세요</strong>
          <small>HWP · PDF · DOCX · 이미지 · 텍스트</small>
        </label>}
      </div>
      <Field label="제목" required><input name="title" required maxLength={255} disabled={busy} value={title}
        onChange={event => setTitle(event.target.value)} placeholder="파일을 고르면 이름으로 채워집니다" /></Field>
      <div className="form-grid">
        <Field label="분류"><select name="category" disabled={busy}>{CATEGORIES.map(category => <option key={category}>{category}</option>)}</select></Field>
        <Field label="권한 등급" hint="이 등급 이상인 사용자가 볼 수 있습니다."><select name="security_grade" disabled={busy}>
          {[1, 2, 3, 4, 5].map(grade => <option key={grade} value={grade}>{grade}등급</option>)}</select></Field>
      </div>
      <Notice icon={Layers}>전사 문서로 등록하고 바로 검색 색인을 만듭니다. 파일이 크면 1분쯤 걸릴 수 있습니다.</Notice>
      <div className="btn-row end">
        <button type="button" className="btn" disabled={busy} onClick={onClose}>취소</button>
        <button className="btn btn-primary" disabled={busy || !file}>{busy ? <Spinner size={15} /> : <Upload size={15} />}{busy ? '문서 처리 중…' : '등록'}</button>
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
  const [category, setCategory] = useState('');
  const [status, setStatus] = useState('');
  const [sort, setSort] = useState('recent');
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

  const all = docs ?? [];
  const counts = { ready: 0, pending: 0, off: 0 };
  all.forEach(doc => { counts[docStatus(doc)] += 1; });
  const chunks = all.reduce((total, doc) => total + (doc.chunks ?? 0), 0);
  const categories = CATEGORIES.filter(item => all.some(doc => doc.category === item));
  const q = query.trim().toLowerCase();
  const visible = all
    .filter(doc => (!category || doc.category === category) && (!status || docStatus(doc) === status)
      && (!q || `${doc.title} ${doc.file_name ?? ''} ${doc.category} ${doc.domain ?? ''}`.toLowerCase().includes(q)))
    .sort((a, b) => sort === 'title' ? a.title.localeCompare(b.title, 'ko')
      : String(b.registered_at ?? '').localeCompare(String(a.registered_at ?? '')) || b.doc_id - a.doc_id);
  return <div className="page wide">
    <PageHeader title="사내 문서 관리" description={description}
      actions={<button type="button" className="btn btn-primary" disabled={busy || !docs} onClick={() => setAdding(true)}><Plus size={16} />문서 등록</button>} />
    {error ? <ErrorState message={error} onRetry={() => setRetry(value => value + 1)} /> : !docs ? <Loading /> : <>
      <div className="stat-grid four">
        <Stat icon={BookOpen} label="등록 문서" value={`${number(all.length)}개`} detail={categories.join(' · ') || '분류 없음'} />
        <Stat icon={CircleCheck} label="검색 가능" value={`${number(counts.ready)}개`} detail="에이전트가 찾아 읽을 수 있는 문서" tone="ok" />
        <Stat icon={CircleAlert} label="확인 필요" value={`${number(counts.pending)}개`} tone="warn"
          detail={counts.pending ? '색인이 없어 검색되지 않습니다' : '색인이 빠진 문서가 없습니다'} />
        <Stat icon={Layers} label="검색 조각" value={`${number(chunks)}개`} detail="에이전트가 찾아 읽는 단위" tone="violet" />
      </div>
      <section className="card doc-admin">
        <div className="doc-admin-bar">
          <Segmented label="분류" value={category} onChange={setCategory} items={[{ key: '', label: '전체', count: all.length },
            ...categories.map(item => ({ key: item, label: item, count: all.filter(doc => doc.category === item).length }))]} />
          <span className="spacer" />
          <SearchInput value={query} onChange={setQuery} placeholder="제목·파일·업무로 검색" />
          <select className="select select-sm" value={status} onChange={event => setStatus(event.target.value)} aria-label="상태">
            <option value="">모든 상태</option>
            {Object.entries(STATUS).map(([key, item]) => <option key={key} value={key}>{item.label} ({counts[key]})</option>)}
          </select>
          <select className="select select-sm" value={sort} onChange={event => setSort(event.target.value)} aria-label="정렬">
            <option value="recent">최근 등록순</option>
            <option value="title">이름순</option>
          </select>
        </div>
        {counts.pending > 0 && !status && <Notice tone="warn" icon={CircleAlert}
          action={<button type="button" className="btn btn-sm" onClick={() => setStatus('pending')}>확인 필요만 보기</button>}>
          색인이 없는 문서 {counts.pending}개는 에이전트가 검색하지 못합니다. 파일을 다시 등록해 주세요.
        </Notice>}
        <DataTable label="관리 문서" className="flush" empty={all.length ? '조건에 맞는 문서가 없습니다.' : '등록된 문서가 없습니다. 오른쪽 위 ‘문서 등록’으로 추가하세요.'} columns={[
          { key: 'doc', title: '문서' }, { key: 'category', title: '분류', width: 96 }, { key: 'scope', title: '공개 범위', width: 150 },
          { key: 'chunks', title: '검색 조각', width: 96, align: 'right' }, { key: 'date', title: '등록일', width: 110 },
          { key: 'status', title: '상태', width: 110 }, { key: 'actions', title: '', width: 56, align: 'right' }]}
          rows={visible.map(doc => {
            const state = STATUS[docStatus(doc)];
            return <tr key={doc.doc_id} className={docStatus(doc) === 'off' ? 'is-muted' : ''}>
              <th scope="row"><div className="doc-cell">
                <FileKind name={doc.file_name} />
                <span><strong title={doc.title}>{doc.title}</strong>
                  <span className="cell-sub" title={doc.file_name ?? ''}>{doc.file_name ?? '파일 없음'}{doc.version > 1 ? ` · ${doc.version}번째 판` : ''}</span></span>
              </div></th>
              <td><Badge tone="primary">{doc.category}</Badge>{doc.domain && <span className="cell-sub">{doc.domain}</span>}</td>
              <td>{DOC_SCOPE[doc.scope] ?? doc.scope}<span className="cell-sub"><span className="grade-chip">{doc.security_grade}</span>등급 이상</span></td>
              <td className="num">{number(doc.chunks ?? 0)}</td>
              <td>{doc.registered_at ? dateOnly(doc.registered_at) : '—'}</td>
              <td><span title={state.hint}><Badge tone={state.tone}>{state.label}</Badge></span></td>
              <td><div className="cell-actions"><button type="button" className="btn btn-icon btn-ghost btn-sm" disabled={busy}
                aria-label={`${doc.title} 삭제`} title="삭제" onClick={() => remove(doc)}><Trash2 size={15} /></button></div></td>
            </tr>;
          })} />
        <footer className="doc-admin-foot">{visible.length === all.length ? `전체 ${number(all.length)}개` : `${number(all.length)}개 중 ${number(visible.length)}개`}</footer>
      </section>
    </>}
    {adding && <AddDocument busy={busy} onClose={() => setAdding(false)}
      onSubmit={form => change('', { method: 'POST', body: form }, '문서를 등록했습니다.')} />}
  </div>;
}
