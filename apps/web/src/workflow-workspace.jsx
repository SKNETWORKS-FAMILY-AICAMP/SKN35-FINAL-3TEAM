import React, { useCallback, useEffect, useState } from 'react';
import { Plus, Workflow } from 'lucide-react';
import { WorkflowEditor } from './workflow-editor';
import { initialWorkflow, restoreWorkflow, serializeWorkflow } from './workflow-graph';

const PAGE_SIZE = 50;
const snapshot = (name, graph) => JSON.stringify({ name: name.trim(), graph: serializeWorkflow(graph) });

function fromSaved(record) {
  const graph = restoreWorkflow(record.graph);
  return { id: record.id, name: record.name, graph, version: record.version, saved: snapshot(record.name, graph) };
}

export function WorkflowWorkspace({ draft, setDraft, request, tools, theme, paletteHost, editing, setEditing }) {
  const [items, setItems] = useState(null);
  const [offset, setOffset] = useState(0);
  const [reload, setReload] = useState(0);
  const [busy, setBusy] = useState(false);
  const [feedback, setFeedback] = useState(null);
  const listing = !editing;
  const dirty = draft !== null && snapshot(draft.name, draft.graph) !== draft.saved;
  const setGraph = useCallback(change => setDraft(previous =>
    previous ? { ...previous, graph: change(previous.graph) } : previous), [setDraft]);

  useEffect(() => {
    if (!listing) return;
    let current = true;
    setItems(null);
    request(`?offset=${offset}`).then(records => { if (current) setItems(records); })
      .catch(error => { if (current) setFeedback({ text: error.message, error: true }); });
    return () => { current = false; };
  }, [listing, offset, reload, request]);

  function create() {
    if (dirty && !window.confirm('저장하지 않은 변경사항을 지우고 새 워크플로를 만들까요?')) return;
    const graph = initialWorkflow();
    setFeedback(null);
    setDraft({ id: null, name: '', graph, version: null, saved: snapshot('', graph) });
    setEditing(true);
  }

  async function open(id) {
    if (dirty && draft.id === id) {
      setFeedback(null);
      setEditing(true);
      return;
    }
    if (dirty && !window.confirm('저장하지 않은 변경사항을 지우고 선택한 워크플로를 열까요?')) return;
    setBusy(true);
    setFeedback(null);
    try {
      setDraft(fromSaved(await request('/' + encodeURIComponent(id))));
      setEditing(true);
    } catch (error) {
      setFeedback({ text: error.message, error: true });
    } finally {
      setBusy(false);
    }
  }

  function back() {
    setFeedback(null);
    setEditing(false);
  }

  async function save(event) {
    event.preventDefault();
    const name = draft.name.trim();
    if (!name || busy) return;
    setBusy(true);
    setFeedback(null);
    try {
      const body = { name, graph: serializeWorkflow(draft.graph) };
      if (draft.id) body.version = draft.version;
      const result = await request(draft.id ? '/' + encodeURIComponent(draft.id) : '', {
        method: draft.id ? 'PUT' : 'POST', body,
      });
      setDraft(previous => previous?.id === draft.id && previous.version === draft.version
        ? { ...previous, id: result.id, name: result.name, version: result.version,
            saved: snapshot(result.name, restoreWorkflow(result.graph)) }
        : previous);
      setFeedback({ text: '워크플로를 저장했습니다.' });
    } catch (error) {
      setFeedback({ text: error.message, error: true });
    } finally {
      setBusy(false);
    }
  }

  return <>
    {feedback && <p role={feedback.error ? 'alert' : 'status'} className={`notice ${feedback.error ? 'error' : 'ok'}`}>{feedback.text}</p>}
    {listing ? <section className="panel members-directory" aria-label="저장한 워크플로">
      <div className="members-toolbar">
        <h2>저장한 워크플로</h2>
        <div className="actions">
          {dirty && <button type="button" className="quiet" onClick={() => { setFeedback(null); setEditing(true); }} disabled={busy}>편집 계속</button>}
          <button type="button" className="primary" onClick={create} disabled={busy}><Plus size={16} />새 워크플로</button>
        </div>
      </div>
      {items === null && !feedback?.error && <p className="members-toolbar muted" role="status">워크플로를 불러오는 중입니다.</p>}
      {items === null && feedback?.error && <button type="button" className="quiet workflow-retry" onClick={() => {
        setFeedback(null); setReload(value => value + 1);
      }}>다시 불러오기</button>}
      {items?.length === 0 && <p className="members-toolbar muted">저장한 워크플로가 없습니다.</p>}
      {!!items?.length && <ul className="saved-workflows">{items.slice(0, PAGE_SIZE).map(item => <li key={item.id}>
        <Workflow size={17} aria-hidden="true" />
        <div><strong>{item.name}</strong><small className="muted">수정 {new Date(item.updated_at).toLocaleString('ko-KR')}</small></div>
        <button type="button" className="quiet" aria-label={`${item.name} 열기`} disabled={busy} onClick={() => open(item.id)}>열기</button>
      </li>)}</ul>}
      {items && (offset > 0 || items.length > PAGE_SIZE) && <div className="members-toolbar">
        <button type="button" className="quiet" disabled={!offset || busy} onClick={() => setOffset(value => value - PAGE_SIZE)}>이전</button>
        <button type="button" className="quiet" disabled={items.length <= PAGE_SIZE || busy} onClick={() => setOffset(value => value + PAGE_SIZE)}>다음</button>
      </div>}
    </section> : <>
      <form className="panel workflow-save-bar" onSubmit={save}>
        <button type="button" className="quiet" onClick={back} disabled={busy}>목록</button>
        <label>워크플로 이름<input required maxLength={100} value={draft.name} disabled={busy}
          onChange={event => {
            const name = event.target.value;
            setDraft(previous => ({ ...previous, name }));
          }} /></label>
        <button className="primary" disabled={busy || !draft.name.trim()}>{busy ? '저장 중…' : '저장'}</button>
      </form>
      <div className="workflow-draft" inert={busy || undefined}>
        <WorkflowEditor graph={draft.graph} setGraph={setGraph} tools={tools} theme={theme} paletteHost={paletteHost} busy={busy} />
      </div>
    </>}
  </>;
}
