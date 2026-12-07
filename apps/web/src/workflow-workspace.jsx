import React, { useCallback, useState } from 'react';
import { WorkflowEditor } from './workflow-editor';
import { nodeStatuses, WorkflowRunPanel } from './workflow-run';
import { WorkflowHistory } from './workflow-history';
import { restoreWorkflow, serializeWorkflow } from './workflow-graph';
import { t } from './i18n';

const snapshot = (name, graph) => JSON.stringify({ name: name.trim(), graph: serializeWorkflow(graph) });

export function makeWorkflowDraft(graph, settings = {}) {
  const draft = { graph, id: null, name: '', version: null, published: null, targetAgent: null, readOnly: false, ...settings };
  return { ...draft, saved: snapshot(draft.name, graph) };
}

export function WorkflowWorkspace({ user, draft, setDraft, request, tools, agents, theme, paletteHost, onBack, onSaved }) {
  const [busy, setBusy] = useState(false);
  const [feedback, setFeedback] = useState(null);
  const [runSteps, setRunSteps] = useState([]);
  const [historyReload, setHistoryReload] = useState(0);
  const refreshHistory = useCallback(() => setHistoryReload(value => value + 1), []);
  const dirty = snapshot(draft.name, draft.graph) !== draft.saved;
  const editable = !draft.readOnly && !busy;
  const setGraph = useCallback(change => setDraft(previous =>
    previous ? { ...previous, graph: change(previous.graph) } : previous), [setDraft]);

  function back() {
    if (!dirty || window.confirm(t('저장하지 않은 변경사항을 두고 돌아갈까요?'))) onBack();
  }

  async function save(event) {
    event.preventDefault();
    const name = draft.name.trim();
    if (!name || !editable) return;
    setBusy(true);
    setFeedback(null);
    try {
      const path = draft.targetAgent ? '/for-agent/' + encodeURIComponent(draft.targetAgent) : '/for-agent';
      const record = await request(path, { method: draft.targetAgent ? 'PUT' : 'POST',
        body: { name, graph: serializeWorkflow(draft.graph), version: draft.version } });
      await onSaved(record.agent_id);
    } catch (error) {
      setFeedback({ text: error.message, error: true });
    } finally {
      setBusy(false);
    }
  }

  async function restore(releaseNo) {
    if (!draft.id || !editable || !window.confirm(t('이 버전을 편집 내용으로 불러올까요?'))) return;
    setBusy(true);
    setFeedback(null);
    try {
      const record = await request('/' + encodeURIComponent(draft.id) + '/releases/' + releaseNo + '/restore', { method: 'POST' });
      setDraft(makeWorkflowDraft(restoreWorkflow(record.graph), {
        id: draft.id, targetAgent: draft.targetAgent, name: record.name, version: record.version,
        published: record.published_release_no,
      }));
      setRunSteps([]);
      setFeedback({ text: t('버전을 편집 화면으로 불러왔습니다. 에이전트에 적용하려면 저장하세요.') });
    } catch (error) {
      setFeedback({ text: error.message, error: true });
    } finally {
      setBusy(false);
    }
  }

  return <>
    {feedback && <p role={feedback.error ? 'alert' : 'status'} className={'notice ' + (feedback.error ? 'error' : 'ok')}>{feedback.text}</p>}
    <form className="panel workflow-save-bar" onSubmit={save}>
      <button type="button" className="quiet" onClick={back} disabled={busy}>{t('돌아가기')}</button>
      <label>{t('에이전트 이름')}<input required maxLength={100} value={draft.name} disabled={!editable}
        onChange={event => {
          const name = event.target.value;
          setDraft(previous => ({ ...previous, name }));
        }} /></label>
      {!draft.readOnly && <button className="primary" disabled={busy || !draft.name.trim()}>{t(busy ? '저장 중…' : '저장')}</button>}
      {draft.readOnly && <span className="muted">{t('읽기 전용')}</span>}
    </form>
    <div className="workflow-draft" inert={busy || undefined}>
      <WorkflowEditor graph={draft.graph} setGraph={setGraph} tools={tools} agents={agents} theme={theme} paletteHost={paletteHost}
        busy={!editable} readOnly={draft.readOnly} statuses={nodeStatuses(runSteps)} />
    </div>
    {!draft.readOnly && <WorkflowRunPanel key={draft.id ?? 'new'} user={user} graph={serializeWorkflow(draft.graph)} workflowId={draft.id}
      onSteps={setRunSteps} onFinished={refreshHistory} disabled={busy} />}
    {draft.id && !draft.readOnly && <WorkflowHistory key={'history:' + draft.id} workflowId={draft.id} request={request}
      reload={historyReload} published={draft.published} onShowSteps={setRunSteps} onRestore={restore} disabled={busy} />}
  </>;
}
