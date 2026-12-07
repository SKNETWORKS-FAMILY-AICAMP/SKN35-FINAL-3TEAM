import React, { useEffect, useRef, useState } from 'react';
import { Bot, ChevronRight } from 'lucide-react';
import { agentToolNames, updateWorkflowAgent } from './workflow-graph';
import { t, tf } from './i18n';

const MAX_CARDS_PER_ROW = 3;
const MIN_CARD_WIDTH = 250;
const CARD_GAP = 12;

export function AgentWorkflowMembers({ agent, tools, request, canEdit, Editor, refresh }) {
  const path = '/for-agent/' + encodeURIComponent(agent.agent_id);
  const single = !agent.is_workflow;
  const [record, setRecord] = useState(null);
  const [selectedId, setSelectedId] = useState(null);
  const [saving, setSaving] = useState(false);
  const [feedback, setFeedback] = useState(null);
  const [reload, setReload] = useState(0);
  const [availableColumns, setAvailableColumns] = useState(1);
  const section = useRef(null);

  useEffect(() => {
    if (single) return;
    const observer = new ResizeObserver(([entry]) => {
      const count = Math.floor((entry.contentRect.width + CARD_GAP) / (MIN_CARD_WIDTH + CARD_GAP));
      setAvailableColumns(Math.max(1, Math.min(MAX_CARDS_PER_ROW, count)));
    });
    observer.observe(section.current);
    return () => observer.disconnect();
  }, [single]);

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
      setFeedback({ message: t('변경사항을 저장했습니다.') });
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
    return <Editor key={`${id}:${record.version ?? 'readonly'}`} draft={{
      name: data.name, description: data.description ?? (single ? agent.description : '') ?? '',
      system_prompt: data.systemPrompt ?? '', prompt: data.prompt ?? '', tools: agentToolNames(graph, id),
    }} tools={tools} onSave={value => save(id, value)} submitLabel={t('변경사항 저장')}
      withWorkflowInput disabled={!editable} busy={saving} onCancel={onCancel} />;
  }
  const singleNode = single && agents.find(node =>
    graph.edges.some(edge => edge.targetHandle === 'in' && (edge.source === node.id || edge.target === node.id)));
  const columns = Math.min(availableColumns, Math.max(1, agents.length));
  const cards = agents.map(({ id, data }) =>
    <button key={id} type="button" className={`panel agent-card${selectedId === id ? ' selected' : ''}`}
      aria-expanded={selectedId === id} disabled={saving}
      onClick={() => { setFeedback(null); setSelectedId(previous => previous === id ? null : id); }}>
      <Bot size={20} aria-hidden="true" />
      <span><strong>{data.name}</strong><small>{data.description || t('설명 없음')}</small></span>
      <ChevronRight size={16} aria-hidden="true" />
    </button>
  );
  const selectedIndex = single ? -1 : agents.findIndex(node => node.id === selectedId);
  if (selectedIndex !== -1) {
    const node = agents[selectedIndex];
    const endOfRow = Math.min(agents.length, (Math.floor(selectedIndex / columns) + 1) * columns);
    cards.splice(endOfRow, 0,
      <div className="workflow-member-editor" key={`editor:${node.id}`}>
        {editor(node, () => setSelectedId(null))}
      </div>,
    );
  }
  return <section ref={section} className="workflow-members" aria-label={t(single ? '에이전트 설정' : '워크플로의 구성 에이전트')}>
    {!single && <div className="section-heading"><h3>{graph ? tf('구성 에이전트 · {n}개', { n: agents.length }) : t('구성 에이전트')}</h3></div>}
    {feedback && <div className={`notice ${feedback.error ? 'error' : 'ok'}`} role={feedback.error ? 'alert' : 'status'}>
      {feedback.message}
      {feedback.error && <button type="button" className="quiet" onClick={() => {
        setRecord(null);
        setSelectedId(null);
        setFeedback(null);
        setReload(value => value + 1);
      }}>{t('다시 불러오기')}</button>}
    </div>}
    {!graph && !feedback && <p className="muted" role="status">{t('에이전트 설정을 불러오는 중입니다.')}</p>}
    {graph && (single ? !singleNode : !agents.length) && <p className="muted">{t('에이전트 노드가 없습니다.')}</p>}
    {singleNode && editor(singleNode)}
    {!single && cards.length > 0 && <div className="workflow-member-grid"
      style={{ '--member-columns': columns, gap: CARD_GAP }}>{cards}</div>}
  </section>;
}
