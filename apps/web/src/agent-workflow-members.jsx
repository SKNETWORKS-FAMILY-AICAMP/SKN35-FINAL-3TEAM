import React, { useEffect, useRef, useState } from 'react';
import { Bot, ChevronRight } from 'lucide-react';
import { agentToolNames, updateWorkflowAgent } from './workflow-graph';

const MAX_CARDS_PER_ROW = 3;
const MIN_CARD_WIDTH = 250;
const CARD_GAP = 12;

export function AgentWorkflowMembers({ agent, tools, request, canEdit, Editor, refresh }) {
  const path = '/for-agent/' + encodeURIComponent(agent.agent_id);
  const [record, setRecord] = useState(null);
  const [selectedId, setSelectedId] = useState(null);
  const [saving, setSaving] = useState(false);
  const [feedback, setFeedback] = useState(null);
  const [reload, setReload] = useState(0);
  const [availableColumns, setAvailableColumns] = useState(1);
  const section = useRef(null);

  useEffect(() => {
    const observer = new ResizeObserver(([entry]) => {
      const count = Math.floor((entry.contentRect.width + CARD_GAP) / (MIN_CARD_WIDTH + CARD_GAP));
      setAvailableColumns(Math.max(1, Math.min(MAX_CARDS_PER_ROW, count)));
    });
    observer.observe(section.current);
    return () => observer.disconnect();
  }, []);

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
    try {
      await request(path, { method: 'PUT', body: { name: record.name, graph, version: record.version } });
      setRecord({ ...record, graph, version: record.version + 1 });
      setFeedback({ message: '구성 에이전트 변경사항을 저장했습니다.' });
      await refresh();
    } catch (error) {
      setFeedback({ message: error.message, error: true });
    } finally {
      setSaving(false);
    }
  }

  const graph = record?.graph;
  const agents = graph?.nodes.filter(node => node.data.kind === 'agent') ?? [];
  const columns = Math.min(availableColumns, Math.max(1, agents.length));
  const cards = agents.map(({ id, data }) =>
    <button key={id} type="button" className={`panel agent-card${selectedId === id ? ' selected' : ''}`}
      aria-expanded={selectedId === id} disabled={saving}
      onClick={() => { setFeedback(null); setSelectedId(previous => previous === id ? null : id); }}>
      <Bot size={20} aria-hidden="true" />
      <span><strong>{data.name}</strong><small>{data.description || '설명 없음'}</small></span>
      <ChevronRight size={16} aria-hidden="true" />
    </button>
  );
  const selectedIndex = agents.findIndex(node => node.id === selectedId);
  if (selectedIndex !== -1) {
    const { id, data } = agents[selectedIndex];
    const endOfRow = Math.min(agents.length, (Math.floor(selectedIndex / columns) + 1) * columns);
    cards.splice(endOfRow, 0,
      <div className="workflow-member-editor" key={`editor:${id}:${record.version ?? 'readonly'}`}>
        <Editor draft={{
          name: data.name, description: data.description ?? '', system_prompt: data.systemPrompt ?? '',
          prompt: data.prompt ?? '', tools: agentToolNames(graph, id),
        }} tools={tools} onSave={value => save(id, value)} submitLabel="변경사항 저장"
          withWorkflowInput disabled={!editable} busy={saving} onCancel={() => setSelectedId(null)} />
      </div>,
    );
  }
  return <section ref={section} className="workflow-members" aria-label="워크플로의 구성 에이전트">
    <div className="section-heading"><h3>구성 에이전트{graph ? ` · ${agents.length}개` : ''}</h3></div>
    {feedback && <div className={`notice ${feedback.error ? 'error' : 'ok'}`} role={feedback.error ? 'alert' : 'status'}>
      {feedback.message}
      {feedback.error && <button type="button" className="quiet" onClick={() => {
        setRecord(null);
        setSelectedId(null);
        setFeedback(null);
        setReload(value => value + 1);
      }}>다시 불러오기</button>}
    </div>}
    {!graph && !feedback && <p className="muted" role="status">구성 에이전트를 불러오는 중입니다.</p>}
    {graph && !agents.length && <p className="muted">에이전트 노드가 없습니다.</p>}
    {cards.length > 0 && <div className="workflow-member-grid"
      style={{ '--member-columns': columns, gap: CARD_GAP }}>{cards}</div>}
  </section>;
}
