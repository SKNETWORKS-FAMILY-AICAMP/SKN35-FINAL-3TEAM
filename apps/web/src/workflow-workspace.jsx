import React, { useCallback, useEffect, useState } from 'react';
import { MessageSquare, Plus, Upload, Workflow } from 'lucide-react';
import { WorkflowEditor } from './workflow-editor';
import { nodeStatuses, WorkflowRunPanel } from './workflow-run';
import { WorkflowHistory } from './workflow-history';
import { initialWorkflow, restoreWorkflow, serializeWorkflow } from './workflow-graph';

const PAGE_SIZE = 50;
const snapshot = (name, graph) => JSON.stringify({ name: name.trim(), graph: serializeWorkflow(graph) });

function fromSaved(record) {
  const graph = restoreWorkflow(record.graph);
  return { id: record.id, name: record.name, graph, version: record.version, saved: snapshot(record.name, graph),
    published: record.published_release_no ?? null, unpublished: !!record.unpublished_changes };
}

export function WorkflowWorkspace({ user, agents = [], refreshAgents, openChat, canPublish, draft, setDraft, request, tools, theme,
  paletteHost, editing, setEditing }) {
  const [items, setItems] = useState(null);
  const [offset, setOffset] = useState(0);
  const [reload, setReload] = useState(0);
  const [busy, setBusy] = useState(false);
  const [publishing, setPublishing] = useState(false);
  const [feedback, setFeedback] = useState(null);
  const [runSteps, setRunSteps] = useState([]);  // 실행 패널·실행 기록의 노드 상태 → 캔버스 색칠
  const [historyReload, setHistoryReload] = useState(0);
  const refreshHistory = useCallback(() => setHistoryReload(value => value + 1), []);
  const listing = !editing;
  const dirty = draft !== null && snapshot(draft.name, draft.graph) !== draft.saved;
  const linkedAgent = id => agents.find(agent => agent.workflow_id && agent.workflow_id === id);
  const linked = draft?.id ? linkedAgent(draft.id) : null;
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
    setDraft({ id: null, name: '', graph, version: null, saved: snapshot('', graph), published: null, unpublished: false });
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
            saved: snapshot(result.name, restoreWorkflow(result.graph)),
            published: result.published_release_no ?? null, unpublished: !!result.unpublished_changes }
        : previous);
      setFeedback({ text: result.published_release_no
        ? '초안을 저장했습니다. 채팅에 반영하려면 게시하세요.' : '워크플로를 저장했습니다.' });
    } catch (error) {
      setFeedback({ text: error.message, error: true });
    } finally {
      setBusy(false);
    }
  }

  // 게시: 저장된 초안을 새 버전으로 남기고 채팅 에이전트를 맞춘다. 채팅은 게시한 최신 버전만 실행한다
  async function publish() {
    if (!draft?.id || dirty || busy) return;
    const note = window.prompt('게시 메모 (선택, 무엇이 바뀌었는지)', '');
    if (note === null) return;
    setBusy(true);
    setPublishing(true);
    setFeedback(null);
    try {
      const { release, agent } = await request('/' + encodeURIComponent(draft.id) + '/publish', {
        method: 'POST', body: { note: note.trim() || null } });
      setDraft(previous => previous?.id === draft.id ? { ...previous, published: release.release_no, unpublished: false } : previous);
      await refreshAgents?.();
      refreshHistory();
      setFeedback({ text: `v${release.release_no} 을(를) 게시했습니다. 채팅의 '${agent.name}' 에이전트가 이 버전을 실행합니다.` });
    } catch (error) {
      setFeedback({ text: error.message, error: true });
    } finally {
      setBusy(false);
      setPublishing(false);
    }
  }

  // 게시했던 버전을 초안으로 되돌린다 (게시 기록은 남는다. 채팅은 다시 게시할 때까지 그대로)
  async function restore(releaseNo) {
    if (!draft?.id || busy) return;
    if (!window.confirm(`v${releaseNo} 을(를) 초안으로 불러올까요?${dirty ? ' 저장하지 않은 변경사항은 사라집니다.' : ''}`)) return;
    setBusy(true);
    setFeedback(null);
    try {
      setDraft(fromSaved(await request(`/${encodeURIComponent(draft.id)}/releases/${releaseNo}/restore`, { method: 'POST' })));
      setRunSteps([]);
      setFeedback({ text: `v${releaseNo} 을(를) 초안으로 불러왔습니다. 채팅에 반영하려면 다시 게시하세요.` });
    } catch (error) {
      setFeedback({ text: error.message, error: true });
    } finally {
      setBusy(false);
    }
  }

  const nothingToPublish = !!draft?.published && !draft.unpublished && !dirty;
  const publishState = !draft?.id ? '' : !draft.published ? '아직 게시하지 않음'
    : `게시 v${draft.published}${draft.unpublished || dirty ? ' · 게시 안 된 변경 있음' : ''}`;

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
        <div><strong>{item.name}</strong><small className="muted">수정 {new Date(item.updated_at).toLocaleString('ko-KR')}
          {item.published_release_no ? ` · 게시 v${item.published_release_no}` : ' · 게시 안 됨'}
          {item.unpublished_changes && ' (게시 안 된 변경)'}
          {linkedAgent(item.id) && ' · 채팅에서 사용 중'}</small></div>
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
        <button className="primary" disabled={busy || !draft.name.trim()}>{busy && !publishing ? '저장 중…' : '저장'}</button>
        {canPublish && <button type="button" className="quiet" disabled={busy || !draft.id || dirty || nothingToPublish}
          onClick={publish} title={!draft.id || dirty ? '먼저 저장하세요' : nothingToPublish ? '게시할 변경이 없습니다'
            : '저장된 초안을 새 버전으로 게시합니다. 채팅은 게시한 최신 버전을 실행합니다'}>
          <Upload size={16} />{publishing ? '게시하는 중…' : '게시'}</button>}
        {canPublish && linked && <button type="button" className="quiet" disabled={busy} onClick={() => openChat?.(linked.agent_id)}
          title="채팅은 게시한 최신 버전을 실행합니다"><MessageSquare size={16} />채팅에서 쓰기</button>}
        {publishState && <small className="muted workflow-publish-state">{publishState}</small>}
      </form>
      <div className="workflow-draft" inert={busy || undefined}>
        <WorkflowEditor graph={draft.graph} setGraph={setGraph} tools={tools} theme={theme} paletteHost={paletteHost} busy={busy}
          statuses={nodeStatuses(runSteps)} />
      </div>
      <WorkflowRunPanel key={draft.id ?? 'new'} user={user} graph={serializeWorkflow(draft.graph)} workflowId={draft.id}
        onSteps={setRunSteps} onFinished={refreshHistory} disabled={busy} />
      {draft.id && <WorkflowHistory key={"history:" + draft.id} workflowId={draft.id} request={request} reload={historyReload}
        published={draft.published} onShowSteps={setRunSteps} onRestore={restore} disabled={busy} />}
    </>}
  </>;
}
