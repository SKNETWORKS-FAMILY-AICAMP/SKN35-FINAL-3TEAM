// 워크플로로 저장된 에이전트의 구성 에이전트 편집 (GET/PUT /api/workflows/for-agent/{id}).
// 단일 에이전트(그래프에 에이전트 하나)면 그 설정 폼만, 여러 개면 카드를 눌러 하나씩 편다.
import React, { useEffect, useState } from 'react';
import { Bot, ChevronDown } from 'lucide-react';
import { agentToolNames, updateWorkflowAgent } from '../../lib/workflow-graph';
import { ErrorState, Loading, Notice } from '../../ui';
import { AgentEditor } from './AgentEditor';

export function AgentWorkflowMembers({ agent, tools, request, canEdit, refresh }) {
  const path = '/for-agent/' + encodeURIComponent(agent.agent_id);
  const single = !agent.is_workflow;
  const [record, setRecord] = useState(null);
  const [selectedId, setSelectedId] = useState(null);
  const [saving, setSaving] = useState(false);
  const [feedback, setFeedback] = useState(null);
  const [reload, setReload] = useState(0);

  useEffect(() => {
    const controller = new AbortController();
    request(path, { signal: controller.signal }).then(result => {
      if (!controller.signal.aborted) setRecord(result);
    }).catch(error => {
      if (!controller.signal.aborted) setFeedback({ message: error.message, error: true });
    });
    return () => controller.abort();
  }, [path, request, reload]);

  const editable = canEdit && Number.isInteger(record?.version);

  async function save(id, value) {
    if (!editable || saving) return;
    setSaving(true);
    setFeedback(null);
    const { system_prompt: systemPrompt, tools: selectedTools, ...fields } = value;
    const graph = updateWorkflowAgent(record.graph, id, { ...fields, systemPrompt }, selectedTools, tools);
    const name = single ? fields.name : record.name;
    const body = { name, graph, version: record.version };
    if (single) body.description = fields.description;
    try {
      await request(path, { method: 'PUT', body });
      setRecord({ ...record, name, graph, version: record.version + 1 });
      setFeedback({ message: '변경사항을 저장했습니다.' });
      await refresh();
    } catch (error) {
      setFeedback({ message: error.message, error: true });
    } finally {
      setSaving(false);
    }
  }

  const graph = record?.graph;
  const agents = graph?.nodes.filter(node => node.data.kind === 'agent') ?? [];
  function editor({ id, data }, onCancel) {
    return <AgentEditor key={`${id}:${record.version ?? 'readonly'}`} framed={false} draft={{
      name: data.name, description: data.description ?? (single ? agent.description : '') ?? '',
      system_prompt: data.systemPrompt ?? '', prompt: data.prompt ?? '', tools: agentToolNames(graph, id),
    }} tools={tools} onSave={value => save(id, value)} submitLabel="변경사항 저장"
      withWorkflowInput disabled={!editable} busy={saving} onCancel={onCancel} />;
  }
  const singleNode = single && agents.find(node =>
    graph.edges.some(edge => edge.targetHandle === 'in' && (edge.source === node.id || edge.target === node.id)));

  return <section className="workflow-members" aria-label={single ? '에이전트 설정' : '워크플로의 구성 에이전트'}>
    {!single && <h3 className="section-title">구성 에이전트{graph ? <span className="badge">{agents.length}</span> : null}</h3>}
    {feedback && (feedback.error
      ? <ErrorState message={feedback.message} onRetry={() => { setRecord(null); setSelectedId(null); setFeedback(null); setReload(value => value + 1); }} />
      : <Notice tone="ok">{feedback.message}</Notice>)}
    {!graph && !feedback && <Loading text="에이전트 설정을 불러오는 중입니다." />}
    {graph && (single ? !singleNode : !agents.length) && <p className="muted">에이전트 노드가 없습니다.</p>}
    {singleNode && editor(singleNode)}
    {!single && agents.length > 0 && <div className="member-list">{agents.map(node => {
      const open = selectedId === node.id;
      return <div key={node.id} className={'member-item' + (open ? ' open' : '')}>
        <button type="button" className="member-head" aria-expanded={open} disabled={saving}
          onClick={() => { setFeedback(null); setSelectedId(previous => previous === node.id ? null : node.id); }}>
          <span className="avatar agent sm"><Bot size={15} aria-hidden="true" /></span>
          <span className="member-text"><strong>{node.data.name}</strong><small>{node.data.description || '설명 없음'}</small></span>
          <ChevronDown size={16} className="chev" aria-hidden="true" />
        </button>
        {open && <div className="member-editor">{editor(node, () => setSelectedId(null))}</div>}
      </div>;
    })}</div>}
  </section>;
}
