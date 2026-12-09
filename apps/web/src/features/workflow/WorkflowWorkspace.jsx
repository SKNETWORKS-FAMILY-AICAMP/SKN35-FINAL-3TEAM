// Workflow 편집 화면 (전체 화면): 위 줄(돌아가기·이름·저장) + 왼쪽 구성 요소 + 캔버스·설정 + 테스트 실행·기록
import React, { useCallback, useEffect, useState } from 'react';
import { ArrowLeft, Lock, Save, Workflow } from 'lucide-react';
import { restoreWorkflow, serializeWorkflow } from '../../lib/workflow-graph';
import { Spinner } from '../../ui';
import { useConfirm } from '../../ui/feedback';
import { WorkflowEditor } from './WorkflowEditor';
import { nodeStatuses, WorkflowRunPanel } from './WorkflowRun';
import { WorkflowHistory } from './WorkflowHistory';

const PALETTE_KEY = 'argus-v2.workflowPalette';
const snapshot = (name, graph) => JSON.stringify({ name: name.trim(), graph: serializeWorkflow(graph) });

// unsaved: 초안·팀 구성처럼 내용을 채워 연 새 워크플로. 서버에 저장된 적이 없으므로 처음부터 '저장 안 됨'이다
export function makeWorkflowDraft(graph, { unsaved = false, ...settings } = {}) {
  const draft = { graph, id: null, name: '', version: null, published: null, targetAgent: null, readOnly: false, ...settings };
  return { ...draft, saved: unsaved ? null : snapshot(draft.name, graph) };
}

export function WorkflowWorkspace({ user, draft, setDraft, request, tools, agents, theme, onBack, onSaved, notify }) {
  const confirm = useConfirm();
  const [paletteHost, setPaletteHost] = useState(null);
  const [paletteCollapsed, setPaletteCollapsed] = useState(() => localStorage.getItem(PALETTE_KEY) === 'collapsed');
  const togglePalette = useCallback(() => setPaletteCollapsed(value => !value), []);
  useEffect(() => { localStorage.setItem(PALETTE_KEY, paletteCollapsed ? 'collapsed' : 'open'); }, [paletteCollapsed]);
  const [busy, setBusy] = useState(false);
  const [runSteps, setRunSteps] = useState([]);
  const [historyReload, setHistoryReload] = useState(0);
  const refreshHistory = useCallback(() => setHistoryReload(value => value + 1), []);
  const dirty = snapshot(draft.name, draft.graph) !== draft.saved;
  const editable = !draft.readOnly && !busy;
  const setGraph = useCallback(change => setDraft(previous => previous ? { ...previous, graph: change(previous.graph) } : previous), [setDraft]);

  async function back() {
    if (!dirty || await confirm({ title: '저장하지 않은 변경사항', body: '저장하지 않은 변경사항을 두고 돌아갈까요?', confirmLabel: '돌아가기', danger: true })) onBack();
  }

  async function save(event) {
    event.preventDefault();
    const name = draft.name.trim();
    if (!name || !editable) return;
    setBusy(true);
    try {
      const path = draft.targetAgent ? '/for-agent/' + encodeURIComponent(draft.targetAgent) : '/for-agent';
      const record = await request(path, { method: draft.targetAgent ? 'PUT' : 'POST',
        body: { name, graph: serializeWorkflow(draft.graph), version: draft.version } });
      await onSaved(record.agent_id);
    } catch (error) {
      notify(error.message);
    } finally {
      setBusy(false);
    }
  }

  async function restore(releaseNo) {
    if (!draft.id || !editable || !await confirm({ title: '버전 불러오기', body: '이 버전을 편집 내용으로 불러올까요?', confirmLabel: '불러오기' })) return;
    setBusy(true);
    try {
      const record = await request('/' + encodeURIComponent(draft.id) + '/releases/' + releaseNo + '/restore', { method: 'POST' });
      setDraft(makeWorkflowDraft(restoreWorkflow(record.graph), {
        id: draft.id, targetAgent: draft.targetAgent, name: record.name, version: record.version, published: record.published_release_no,
      }));
      setRunSteps([]);
      notify('버전을 편집 화면으로 불러왔습니다. 에이전트에 적용하려면 저장하세요.', 'ok');
    } catch (error) {
      notify(error.message);
    } finally {
      setBusy(false);
    }
  }

  return <div className="wf-shell">
    <form className="wf-topbar" onSubmit={save}>
      <button type="button" className="btn btn-ghost btn-sm" onClick={back} disabled={busy}><ArrowLeft size={16} />돌아가기</button>
      <span className="wf-divider" />
      <Workflow size={18} className="wf-mark" aria-hidden="true" />
      <input className="wf-name" required maxLength={100} value={draft.name} disabled={!editable} placeholder="에이전트 이름"
        aria-label="에이전트 이름" onChange={event => { const name = event.target.value; setDraft(previous => ({ ...previous, name })); }} />
      {draft.readOnly ? <span className="badge outline"><Lock size={12} aria-hidden="true" />읽기 전용</span>
        : dirty ? <span className="badge warn dot">저장 안 됨</span>
          : draft.targetAgent ? <span className="badge ok dot">저장됨</span> : <span className="badge outline">저장 전</span>}
      <span className="spacer" />
      {!draft.readOnly && <button className="btn btn-primary btn-sm" disabled={busy || !draft.name.trim()}>
        {busy ? <Spinner size={14} /> : <Save size={14} />}{busy ? '저장 중…' : '저장'}</button>}
    </form>
    <div className={'wf-body' + (paletteCollapsed ? ' palette-collapsed' : '')}>
      <aside className="wf-palette-host" ref={setPaletteHost} />
      <div className="wf-main" inert={busy || undefined}>
        <WorkflowEditor graph={draft.graph} setGraph={setGraph} tools={tools} agents={agents} theme={theme} paletteHost={paletteHost}
          paletteCollapsed={paletteCollapsed} onTogglePalette={togglePalette}
          busy={!editable} readOnly={draft.readOnly} statuses={nodeStatuses(runSteps)} />
        {!draft.readOnly && <WorkflowRunPanel key={draft.id ?? 'new'} user={user} graph={serializeWorkflow(draft.graph)} workflowId={draft.id}
          onSteps={setRunSteps} onFinished={refreshHistory} disabled={busy} />}
        {draft.id && !draft.readOnly && <WorkflowHistory key={'history:' + draft.id} workflowId={draft.id} request={request}
          reload={historyReload} published={draft.published} onShowSteps={setRunSteps} onRestore={restore} disabled={busy} />}
      </div>
    </div>
  </div>;
}
