import React, { useCallback, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import {
  addEdge, applyEdgeChanges, applyNodeChanges, Background, BackgroundVariant, BaseEdge, ControlButton, Controls, EdgeLabelRenderer,
  getBezierPath, Handle, MarkerType, Position, ReactFlow, ReactFlowProvider, useReactFlow,
} from '@xyflow/react';
import { Bot, Braces, Calculator, CalendarDays, Check, ClipboardCheck, FileText, Flag, HardDrive, Landmark, Mail, TrendingUp, GitBranch, GripVertical, Hourglass, Network, PanelLeftClose, PanelLeftOpen, Play, Plus, Search, ShieldCheck, Split, Trash2, TriangleAlert, Wrench, X } from 'lucide-react';
import '@xyflow/react/dist/style.css';
import { EFFECT } from '../../lib/format';
import { autoLayoutWorkflow, branchOutputs, canConnectWorkflow, ERROR_LABEL, INPUT_NAME, inputTypes, insertSavedAgent, recoverableKinds, ROLES, roleLabel, workflowEdge } from '../../lib/workflow-graph';

// 종류마다 아이콘 · 색 · 한 줄 설명 (색은 workflow.css 의 --wf-<tone> 이 정한다)
const kinds = {
  llm: { label: 'LLM', icon: Braces, tone: 'llm', hint: '프롬프트로 글을 만들거나 정리합니다.' },
  agent: { label: '에이전트', icon: Bot, tone: 'agent', hint: '모델과 도구를 연결해 스스로 일을 처리합니다.' },
  tool: { label: '도구', icon: Wrench, tone: 'tool', hint: '등록된 사내 도구를 실행합니다.' },
  condition: { label: '조건문', icon: GitBranch, tone: 'flow', hint: '값을 비교해 참과 거짓으로 나눕니다.' },
  router: { label: '라우터', icon: Split, tone: 'flow', hint: '값에 따라 여러 경로 중 하나를 고릅니다.' },
  human_approval: { label: '사람 승인', icon: ShieldCheck, tone: 'approval', hint: '담당자가 승인해야 다음 단계로 넘어갑니다.' },
  rag_search: { label: '사내 문서 검색', icon: Search, tone: 'rag', hint: '사내 문서에서 근거가 되는 내용을 찾습니다.' },
  start: { label: '시작', icon: Play, tone: 'start', hint: '실행할 때 받을 입력을 정합니다.' },
  end: { label: '종료', icon: Flag, tone: 'end', hint: '마지막 결과를 돌려줍니다.' },
};
// 도구는 업무 분류마다 아이콘을 달리해서 목록에서 바로 구분되게 한다
const DOMAIN_ICON = { 계산: Calculator, 날짜: CalendarDays, 문서: FileText, 심사: ClipboardCheck, 여신: Landmark, 메일: Mail, 시장: TrendingUp, 드라이브: HardDrive };
const RUN_BADGE = { running: Hourglass, waiting: Hourglass, done: Check, denied: TriangleAlert, error: TriangleAlert };
const MIME = 'application/x-argus-workflow';
const fitOptions = { maxZoom: 1.1, padding: 0.2 };

function KindTile({ kind, size = 'md', domain }) {
  const { tone } = kinds[kind];
  const Icon = (kind === 'tool' && DOMAIN_ICON[domain]) || kinds[kind].icon;
  return <span className={`wf-tile wf-tone-${tone} ${size}`} aria-hidden="true"><Icon size={size === 'sm' ? 15 : 19} strokeWidth={1.9} /></span>;
}

function WorkflowNode({ id, data, selected }) {
  const { kind, name, runStatus } = data;
  const { label } = kinds[kind];
  const Badge = RUN_BADGE[runStatus];
  return <div className={`workflow-node workflow-node-${kind}${selected ? ' selected' : ''}`}>
    {kind !== 'start' && <Handle type="target" id="in" position={Position.Left} className="wf-in" aria-label="실행 입력" />}
    {kind !== 'end' && !branchOutputs[kind] && <Handle type="source" id="out" position={Position.Right} className="wf-out" aria-label="실행 출력" />}
    {(kind === 'llm' || kind === 'tool') && <Handle type="source" id="resource" position={Position.Top}
      className="workflow-resource-handle" aria-label={kind === 'llm' ? '모델 연결' : '도구 연결'} />}
    {Badge && <span className={`wf-run-badge ${runStatus}`} aria-hidden="true"><Badge size={11} strokeWidth={2.6} /></span>}
    <div className="wf-node-main">
      <KindTile kind={kind} domain={data.domain} />
      <div className="wf-node-text">
        <small>{label}{kind === 'agent' && data.role && <span className="workflow-role-badge">{roleLabel(data.role)}</span>}<span className="workflow-node-id">#{id}</span></small>
        <strong>{name || label}</strong>
        {data.description && <span className="workflow-item-description" title={data.description}>{data.description}</span>}
      </div>
    </div>
    {branchOutputs[kind] && <div className="workflow-branch-ports">
      {branchOutputs[kind].map(([id, title]) => <div key={id}>
        <span>{title}</span><Handle type="source" id={id} position={Position.Right} className="wf-out" aria-label={title + ' 출력'} />
      </div>)}
    </div>}
    {data.onError === 'branch' && recoverableKinds.has(kind) && <div className="workflow-branch-ports workflow-error-port">
      <div><span>{ERROR_LABEL}</span><Handle type="source" id="error" position={Position.Right} className="wf-out" aria-label="실패 출력" /></div>
    </div>}
    {kind === 'agent' && <div className="workflow-node-ports"><span>모델</span><span>도구</span></div>}
    {kind === 'agent' && <>
      <Handle type="target" id="model" position={Position.Bottom} style={{ left: '25%' }}
        className="workflow-resource-handle" aria-label="모델 입력" />
      <Handle type="target" id="tool" position={Position.Bottom} style={{ left: '75%' }}
        className="workflow-resource-handle" aria-label="도구 입력" />
    </>}
  </div>;
}

// 부드러운 곡선 + 분기 이름표 + 마우스를 올리면 지우기 버튼
function WorkflowEdge({ id, sourceX, sourceY, targetX, targetY, sourcePosition, targetPosition, label, markerEnd, data }) {
  const [path, labelX, labelY] = getBezierPath({ sourceX, sourceY, targetX, targetY, sourcePosition, targetPosition, curvature: 0.35 });
  const showDelete = data?.hovered && data?.onDelete;
  return <>
    <BaseEdge id={id} path={path} markerEnd={markerEnd} interactionWidth={22} />
    {(label || showDelete) && <EdgeLabelRenderer>
      <div className="wf-edge-label nodrag nopan" style={{ transform: `translate(-50%, -50%) translate(${labelX}px, ${labelY}px)` }}
        onMouseEnter={data?.keep} onMouseLeave={data?.release}>
        {label && <span className={'wf-edge-chip' + (data?.error ? ' error' : '')}>{label}</span>}
        {showDelete && <button type="button" className="wf-edge-delete" aria-label="연결 지우기" title="연결 지우기"
          onClick={() => data.onDelete(id)}><Trash2 size={12} /></button>}
      </div>
    </EdgeLabelRenderer>}
  </>;
}

const nodeTypes = { workflow: WorkflowNode };
const edgeTypes = { workflow: WorkflowEdge };

// 실패 처리 (LLM·문서 검색·도구·에이전트). 쓰기·발송 도구는 같은 일을 두 번 할 수 있어 서버가 재시도하지 않는다
function FailureSettings({ data, edit, retryBlocked }) {
  return <fieldset className="workflow-inputs">
    <legend>실패 처리</legend>
    <div className="workflow-input-row">
      <label>재시도<select value={data.retries ?? 0} disabled={retryBlocked}
        onChange={event => edit('retries', Number(event.target.value) || undefined)}>
        {[0, 1, 2, 3].map(n => <option key={n} value={n}>{n ? `${n}번` : '안 함'}</option>)}
      </select></label>
      <label>제한 시간(초)<input type="number" min={1} max={600} placeholder="없음" value={data.timeoutSec ?? ''}
        onChange={event => {
          const value = Math.round(Number(event.target.value));
          edit('timeoutSec', value >= 1 ? Math.min(value, 600) : undefined);
        }} /></label>
    </div>
    {retryBlocked && <small className="muted">쓰기·발송 도구를 쓰는 요소는 중복 실행을 막으려고 재시도하지 않습니다.</small>}
    <label>끝내 실패하면<select value={data.onError ?? 'stop'} onChange={event => edit('onError', event.target.value)}>
      <option value="stop">실행 멈춤</option>
      <option value="default">대체값으로 계속</option>
      <option value="branch">실패 경로로 계속</option>
    </select></label>
    {data.onError === 'default' && <label>대체값<textarea rows={2} maxLength={4000} value={data.fallback ?? ''}
      placeholder="예: 조회하지 못했습니다." onChange={event => edit('fallback', event.target.value)} /></label>}
    {data.onError === 'branch' && <small className="muted">요소 오른쪽의 '실패' 출력을 다음 요소에 연결하세요. 오류 내용이 결과로 넘어갑니다.</small>}
    <small className="muted">권한 거부·승인 반려는 실패가 아니라 막힘이라 넘어가지 않습니다.</small>
  </fieldset>;
}

// 시작 노드 입력 항목 편집. 이름은 변수로 쓰므로 영문·숫자·_ 만, 화면 이름(label)은 자유롭게
function InputFields({ fields, onChange }) {
  const update = (index, patch) => onChange(fields.map((field, i) => i === index ? { ...field, ...patch } : field));
  function add() {
    let n = fields.length + 1;
    while (fields.some(field => field.name === `field_${n}`)) n += 1;
    onChange([...fields, { name: `field_${n}`, label: '', type: 'text', required: false }]);
  }
  const names = fields.map(field => field.name);
  return <fieldset className="workflow-inputs">
    <legend>입력 항목</legend>
    {!fields.length && <p className="muted">실행할 때 받을 값(고객번호, 기준일 등)을 정의하세요.</p>}
    {fields.map((field, index) => {
      const badName = !INPUT_NAME.test(field.name) || names.indexOf(field.name) !== index;
      return <div key={index} className="workflow-input-field">
        <div className="workflow-input-row">
          <label>표시 이름<input maxLength={100} value={field.label ?? ''} placeholder="고객번호"
            onChange={event => update(index, { label: event.target.value })} /></label>
          <button type="button" className="btn btn-icon btn-ghost btn-sm" aria-label={`${field.label || field.name} 항목 삭제`}
            onClick={() => onChange(fields.filter((_, i) => i !== index))}><X size={15} /></button>
        </div>
        <div className="workflow-input-row">
          <label>변수 이름<input maxLength={40} value={field.name} aria-invalid={badName || undefined}
            onChange={event => update(index, { name: event.target.value.replace(/\s/g, '_') })} /></label>
          <label>형식<select value={field.type ?? 'text'} onChange={event => {
            const type = event.target.value;
            update(index, type === 'select' ? { type, options: field.options?.length ? field.options : ['선택 1'] }
              : { type, options: undefined });
          }}>{inputTypes.map(([value, label]) => <option key={value} value={value}>{label}</option>)}</select></label>
        </div>
        {field.type === 'select' && <label>선택지 (쉼표로 구분)<input maxLength={1000}
          value={(field.options ?? []).join(', ')}
          onChange={event => update(index, { options: event.target.value.split(',').map(item => item.trim()).filter(Boolean) })} /></label>}
        <label className="check"><input type="checkbox" checked={!!field.required}
          onChange={event => update(index, { required: event.target.checked })} />필수</label>
        {badName ? <small className="error">영문으로 시작하고 영문·숫자·_ 만, 겹치지 않게 써 주세요.</small>
          : <small className="muted">사용: <code>{`{{input.${field.name}}}`}</code></small>}
      </div>;
    })}
    <button type="button" className="btn btn-sm" disabled={fields.length >= 20} onClick={add}><Plus size={15} />항목 추가</button>
  </fieldset>;
}

function WorkflowCanvas({ graph, setGraph, tools, agents = [], theme, paletteHost, paletteCollapsed = false, onTogglePalette, busy, readOnly = false, statuses = {} }) {
  const { fitView, screenToFlowPosition } = useReactFlow();
  const [query, setQuery] = useState('');
  const [tab, setTab] = useState('base');
  const [domain, setDomain] = useState('');
  const [hoverEdge, setHoverEdge] = useState(null);
  const leaveTimer = useRef(null);
  const selected = graph.nodes.find(node => node.selected);
  const tool = tools[0];
  const selectedTool = selected?.data.kind === 'tool' ? tools.find(item => item.name === selected.data.toolName) : null;
  const canSearchDocs = tools.some(item => item.name === 'search_doc');

  const onNodesChange = useCallback(changes => {
    setGraph(previous => {
      const nodes = applyNodeChanges(changes, previous.nodes);
      const removed = new Set(changes.filter(change => change.type === 'remove').map(change => change.id));
      const edges = removed.size ? previous.edges.filter(edge => !removed.has(edge.source) && !removed.has(edge.target)) : previous.edges;
      return { ...previous, nodes, edges };
    });
  }, [setGraph]);

  const onEdgesChange = useCallback(changes => {
    setGraph(previous => ({ ...previous, edges: applyEdgeChanges(changes, previous.edges) }));
  }, [setGraph]);

  const onConnect = useCallback(connection => {
    setGraph(previous => {
      if (!canConnectWorkflow(previous, connection)) return previous;
      const edges = addEdge(workflowEdge(connection), previous.edges);
      return { ...previous, edges };
    });
  }, [setGraph]);

  function addNode(kind, position, catalogTool = tool) {
    if (busy || readOnly) return;
    if (!Object.hasOwn(kinds, kind) || (kind === 'tool' && !catalogTool) || (kind === 'rag_search' && !canSearchDocs)) return;
    setGraph(previous => {
      const data = { kind, name: kind === 'tool' ? catalogTool.display_name : kinds[kind].label };
      if (kind === 'tool') data.toolName = catalogTool.name;
      if (kind === 'agent') data.systemPrompt = '';
      if (kind === 'llm') data.prompt = '';
      if (kind === 'start' || kind === 'end') data.variable = kind === 'start' ? 'input' : 'output';
      const node = {
        id: String(previous.nextId), type: 'workflow', data, selected: true,
        position: position ?? { x: 235 + ((previous.nextId - 3) % 3) * 24, y: 120 + (previous.nextId - 3) * 42 },
      };
      return { ...previous, nextId: previous.nextId + 1, nodes: [...previous.nodes.map(item =>
        item.selected ? { ...item, selected: false } : item), node] };
    });
  }

  function addSavedAgent(agent, position) {
    if (busy || readOnly || !agent) return;
    setGraph(previous => insertSavedAgent(previous, agent, position ??
      { x: 235 + (previous.nextId % 3) * 24, y: 120 + (previous.nextId - 3) * 42 }, tools));
  }

  function onDrop(event) {
    event.preventDefault();
    const kind = event.dataTransfer.getData(MIME);
    if (!kind) return;
    const identifier = event.dataTransfer.getData('text/plain');
    const position = screenToFlowPosition({ x: event.clientX, y: event.clientY });
    if (kind === 'saved-agent') {
      addSavedAgent(agents.find(item => item.agent_id === identifier), position);
      return;
    }
    const registeredTool = tools.find(item => item.name === identifier);
    if (kind === 'tool' && !registeredTool) return;
    addNode(kind, position, registeredTool);
  }

  function edit(field, value) {
    setGraph(previous => {
      const nodes = previous.nodes.map(node => node.id === selected.id
        ? { ...node, data: { ...node.data, [field]: value === 'stop' && field === 'onError' ? undefined : value } } : node);
      // 실패 경로를 끄면 그 출력에 이어진 선도 지운다
      const edges = field === 'onError' && value !== 'branch'
        ? previous.edges.filter(edge => !(edge.source === selected.id && edge.sourceHandle === 'error')) : previous.edges;
      return { ...previous, nodes, edges };
    });
  }

  // 실행 패널의 노드 상태를 그릴 때만 덧씌운다 (저장하는 그래프에는 넣지 않는다)
  const statusNodes = graph.nodes.map(node => {
    const status = statuses[node.id];
    const shown = status ? { ...node, className: 'run-' + status, data: { ...node.data, runStatus: status } } : node;
    if (node.data.kind !== 'tool') return shown;
    const available = tools.find(item => item.name === node.data.toolName);
    return { ...shown, data: { ...shown.data, name: available ? node.data.name : '사용할 수 없는 도구',
      description: available?.description, domain: available?.domain } };
  });

  // 선은 그릴 때만 곡선 모양으로 바꾼다 (저장하는 그래프의 선 형식은 그대로)
  const keep = useCallback(() => clearTimeout(leaveTimer.current), []);
  const release = useCallback(() => {
    clearTimeout(leaveTimer.current);
    leaveTimer.current = setTimeout(() => setHoverEdge(null), 180);
  }, []);
  const deleteEdge = useCallback(edgeId => {
    setGraph(previous => ({ ...previous, edges: previous.edges.filter(edge => edge.id !== edgeId) }));
    setHoverEdge(null);
  }, [setGraph]);
  const shownEdges = graph.edges.map(edge => {
    const resource = edge.sourceHandle === 'resource';
    const error = edge.sourceHandle === 'error';
    const active = statuses[edge.target] === 'running' || statuses[edge.target] === 'waiting';
    const color = edge.selected ? 'var(--primary)' : error ? 'var(--danger)' : resource ? 'var(--wf-edge-soft)' : 'var(--wf-edge)';
    return { ...edge, type: 'workflow',
      className: [edge.className, active && 'is-active', statuses[edge.target] === 'done' && 'is-done'].filter(Boolean).join(' '),
      markerEnd: resource ? undefined : { type: MarkerType.ArrowClosed, width: 14, height: 14, color },
      data: { hovered: hoverEdge === edge.id, error, keep, release, onDelete: readOnly || busy ? null : deleteEdge } };
  });

  const resources = selected?.data.kind === 'agent'
    ? graph.edges.filter(edge => edge.target === selected.id && edge.sourceHandle === 'resource')
      .map(edge => graph.nodes.find(node => node.id === edge.source)).filter(Boolean)
    : [];
  // 서버와 같은 규칙: 쓰기·발송(read 가 아닌) 도구를 쓰면 재시도하지 않는다. 모르는 도구는 쓰기로 본다
  const writes = name => (tools.find(item => item.name === name)?.effect ?? 'write') !== 'read';
  const retryBlocked = selected?.data.kind === 'tool' ? writes(selected.data.toolName)
    : selected?.data.kind === 'agent' ? resources.some(node => node.data.kind === 'tool' && writes(node.data.toolName)) : false;
  const term = query.trim().toLowerCase();
  const matches = (...texts) => !term || texts.some(text => text?.toLowerCase().includes(term));
  const dragData = (kind, identifier) => event => {
    event.dataTransfer.setData(MIME, kind);
    if (identifier) event.dataTransfer.setData('text/plain', identifier);
    event.dataTransfer.effectAllowed = 'copy';
  };
  function paletteItem({ key, kind, title, hint, identifier, onAdd, label, effect, domain: area }) {
    return <li key={key}><button type="button" className="wf-add" draggable onDragStart={dragData(kind === 'saved' ? 'saved-agent' : kind, identifier)}
      onClick={onAdd} aria-label={label ?? `${title} 추가`}>
      <KindTile kind={kind === 'saved' ? 'agent' : kind} size="sm" domain={area} />
      <span className="workflow-palette-item">
        <strong>{title}{effect && effect !== 'read' && <span className={`wf-effect ${effect}`}>{EFFECT[effect] ?? effect}</span>}</strong>
        {hint && <small title={hint}>{hint}</small>}
      </span>
      <GripVertical className="workflow-add-icon" size={14} aria-hidden="true" />
    </button></li>;
  }
  const base = kind => (kind !== 'rag_search' || canSearchDocs) && matches(kinds[kind].label, kinds[kind].hint)
    && paletteItem({ key: kind, kind, title: kinds[kind].label, hint: kinds[kind].hint, onAdd: () => addNode(kind) });
  const toolItem = item => paletteItem({ key: 'tool:' + item.name, kind: 'tool', title: item.display_name, hint: item.description,
    identifier: item.name, effect: item.effect, domain: item.domain, onAdd: () => addNode('tool', undefined, item), label: item.display_name + ' 배치' });
  const agentItem = agent => paletteItem({ key: 'agent:' + agent.agent_id, kind: 'saved', title: agent.name,
    hint: agent.description || '저장된 단일 에이전트', identifier: agent.agent_id, onAdd: () => addSavedAgent(agent), label: agent.name + ' 배치' });
  const group = (title, items) => {
    const shown = items.filter(Boolean);
    return shown.length ? <div key={title} className="wf-palette-group"><h3>{title}<span>{shown.length}</span></h3><ul>{shown}</ul></div> : null;
  };
  // 도구는 업무 분류(domain)로 묶는다
  const domains = [...new Set(tools.map(item => item.domain || '기타'))];
  const shownTools = tools.filter(item => (!domain || (item.domain || '기타') === domain) && matches(item.display_name, item.description, item.name, item.domain));
  const toolGroups = domains.map(name => group(name, shownTools.filter(item => (item.domain || '기타') === name).map(toolItem)));
  const shownAgents = agents.filter(agent => matches(agent.name, agent.description));
  const baseGroups = [
    group('시작과 끝', [base('start'), base('end')]),
    group('AI', [base('llm'), base('agent'), base('rag_search')]),
    group('흐름 제어', [base('condition'), base('router'), base('human_approval')]),
  ];
  const tabs = [
    { key: 'base', label: '기본', count: Object.keys(kinds).length - 1 - (canSearchDocs ? 0 : 1) },
    { key: 'tools', label: '도구', count: tools.length },
    { key: 'agents', label: '에이전트', count: agents.length },
  ];
  // 검색어가 있으면 탭과 상관없이 모든 곳에서 찾는다
  const content = term ? [...baseGroups, group('도구', shownTools.map(toolItem)), group('저장된 에이전트', shownAgents.map(agentItem))]
    : tab === 'tools' ? [<div key="domains" className="wf-domain-chips" role="group" aria-label="업무 분류">
      {[['', '전체', tools.length], ...domains.map(name => [name, name, tools.filter(item => (item.domain || '기타') === name).length])].map(([key, label, count]) =>
        <button key={label} type="button" aria-pressed={domain === key} onClick={() => setDomain(key)}>{label}<span>{count}</span></button>)}
    </div>, ...toolGroups]
      : tab === 'agents' ? [group('새로 만들기', [base('agent')]), group('저장된 단일 에이전트', shownAgents.map(agentItem))]
        : baseGroups;
  const railKinds = ['start', 'llm', 'agent', ...(canSearchDocs ? ['rag_search'] : []), 'condition', 'router', 'human_approval', 'end'];

  return <>
    {paletteHost && createPortal(paletteCollapsed
      ? <nav className="workflow-rail" aria-label="워크플로 구성 요소" inert={busy || undefined}>
        <button type="button" className="wf-rail-toggle" onClick={onTogglePalette} aria-label="구성 요소 펼치기" title="구성 요소 펼치기">
          <PanelLeftOpen size={17} /></button>
        {railKinds.map(kind => <button key={kind} type="button" className="wf-rail-item" draggable onDragStart={dragData(kind)}
          onClick={() => addNode(kind)} aria-label={kinds[kind].label + ' 추가'} title={kinds[kind].label}><KindTile kind={kind} size="sm" /></button>)}
        <button type="button" className="wf-rail-item" onClick={() => { setTab('tools'); onTogglePalette(); }} aria-label="도구 목록 열기" title={`도구 ${tools.length}개`}>
          <KindTile kind="tool" size="sm" /></button>
      </nav>
      : <section className="workflow-palette" aria-label="워크플로 구성 요소" inert={busy || undefined}>
        <div className="wf-palette-head">
          <div className="wf-palette-title">
            <h2>구성 요소</h2>
            <button type="button" className="btn btn-icon btn-ghost btn-sm" onClick={onTogglePalette} aria-label="구성 요소 접기" title="구성 요소 접기">
              <PanelLeftClose size={16} /></button>
          </div>
          <label className="wf-palette-search"><Search size={14} aria-hidden="true" />
            <input type="search" value={query} placeholder="요소·도구·에이전트 검색" aria-label="구성 요소 검색"
              onChange={event => setQuery(event.target.value)} />
          </label>
          {!term && <div className="wf-palette-tabs" role="tablist" aria-label="구성 요소 종류">
            {tabs.map(item => <button key={item.key} type="button" role="tab" aria-selected={tab === item.key} onClick={() => setTab(item.key)}>
              {item.label}<span>{item.count}</span></button>)}
          </div>}
        </div>
        {content.some(Boolean) ? content
          : <p className="wf-palette-empty">{term ? `‘${query}’에 맞는 요소가 없습니다.` : '표시할 요소가 없습니다.'}</p>}
        <p className="wf-palette-foot">끌어다 놓거나 눌러서 캔버스에 추가합니다.</p>
      </section>, paletteHost)}
    <div className="workflow-editor card">
      <section className="workflow-canvas" aria-label="워크플로 캔버스" onDrop={onDrop} onDragOver={event => {
        if (!event.dataTransfer.types.includes(MIME)) return;
        event.preventDefault();
        event.dataTransfer.dropEffect = 'copy';
      }}>
        <ReactFlow nodes={statusNodes} edges={shownEdges} nodeTypes={nodeTypes} edgeTypes={edgeTypes}
          nodesDraggable={!readOnly} nodesConnectable={!readOnly}
          deleteKeyCode={readOnly ? null : ['Backspace', 'Delete']}
          onNodesChange={onNodesChange} onEdgesChange={onEdgesChange} onConnect={onConnect}
          onEdgeMouseEnter={(_, edge) => { keep(); setHoverEdge(edge.id); }} onEdgeMouseLeave={release}
          isValidConnection={connection => canConnectWorkflow(graph, connection)}
          fitView fitViewOptions={fitOptions} colorMode={theme} minZoom={0.3}>
          <Background variant={BackgroundVariant.Dots} gap={20} size={1.6} />
          <Controls showInteractive={false} orientation="horizontal">
            <ControlButton title="자동 정렬" aria-label="자동 정렬" disabled={readOnly || busy || !graph.nodes.length}
              onClick={() => {
                setGraph(autoLayoutWorkflow);
                requestAnimationFrame(() => fitView({ ...fitOptions, duration: 220 }));
              }}><Network size={14} /></ControlButton>
          </Controls>
        </ReactFlow>
        {!graph.nodes.length && !readOnly && <div className="wf-canvas-empty">
          <button type="button" className="wf-canvas-empty-add" onClick={() => addNode('start', { x: 80, y: 160 })} disabled={busy}>
            <Plus size={26} aria-hidden="true" /></button>
          <strong>첫 단계를 추가하세요</strong>
          <span>‘시작’을 놓고 왼쪽 목록에서 요소를 끌어와 이어 붙이면 됩니다.</span>
        </div>}
      </section>
      <aside className="workflow-inspector" aria-label="구성 요소 설정">
        {selected ? <header className="wf-inspector-head">
          <KindTile kind={selected.data.kind} domain={selectedTool?.domain} />
          <div><small>{kinds[selected.data.kind].label} · #{selected.id}</small><h2>{selected.data.name || kinds[selected.data.kind].label}</h2></div>
        </header> : <h2>구성 요소 설정</h2>}
        {selected ? <fieldset className="workflow-inspector-fields" disabled={readOnly}>
          <label>이름<input value={selected.data.name} maxLength={100} onChange={event => edit('name', event.target.value)} /></label>
          {selected.data.kind === 'agent' && <>
            <label>결재선 역할<select value={selected.data.role ?? ''} onChange={event => edit('role', event.target.value || undefined)}>
              <option value="">정하지 않음</option>
              {ROLES.map(role => <option key={role.id} value={role.id}>{role.label}</option>)}
            </select></label>
            <p className="muted">{ROLES.find(role => role.id === selected.data.role)?.hint
              ?? '발송 도구를 연결하면 실행 역할로 정해야 하고, 실행 역할 앞에는 검증 역할이 있어야 저장됩니다.'}</p>
            <label>설명<textarea rows={2} maxLength={1000} value={selected.data.description ?? ''}
              onChange={event => edit('description', event.target.value)} /></label>
            <label>시스템 프롬프트<textarea rows={6} maxLength={4000} value={selected.data.systemPrompt ?? ''}
              onChange={event => edit('systemPrompt', event.target.value)} /></label>
            <label>에이전트에게 줄 입력<textarea rows={3} maxLength={4000} value={selected.data.prompt ?? ''} placeholder="{{last}}"
              onChange={event => edit('prompt', event.target.value)} /></label>
            <dl className="workflow-resources">
              <dt>연결 모델</dt><dd>{resources.find(node => node.data.kind === 'llm')?.data.name || '연결 없음'}</dd>
              <dt>연결 도구</dt><dd>{resources.filter(node => node.data.kind === 'tool')
                .map(node => tools.find(item => item.name === node.data.toolName)?.display_name ?? '사용할 수 없는 도구')
                .join(', ') || '연결 없음'}</dd>
            </dl>
          </>}
          {selected.data.kind === 'llm' && <>
            <p className="muted">모델 · 서버 기본 모델</p>
            <label>프롬프트<textarea rows={5} maxLength={4000} value={selected.data.prompt ?? ''} placeholder="{{last}}"
              onChange={event => edit('prompt', event.target.value)} /></label>
          </>}
          {selected.data.kind === 'tool' && <>
            <p>도구 · {selectedTool?.display_name ?? '사용할 수 없는 도구'}</p>
            <p className="muted">{selectedTool?.description}</p>
            <label>도구 인자 매핑<textarea rows={4} maxLength={4000} value={selected.data.argumentsTemplate ?? ''}
              placeholder={'{"thread_id":"{{last.threads[0].thread_id}}"}'}
              onChange={event => edit('argumentsTemplate', event.target.value)} /></label>
            <p className="muted">인자를 JSON으로 지정하면 입력 문장 대신 이 값을 사용합니다. 매핑에는 LLM을 호출하지 않습니다.</p>
            <label>도구에 넘길 입력<textarea rows={3} maxLength={4000} value={selected.data.prompt ?? ''} placeholder="{{last}}"
              onChange={event => edit('prompt', event.target.value)} /></label>
          </>}
          {(selected.data.kind === 'condition' || selected.data.kind === 'router') && <label>
            {selected.data.kind === 'condition' ? '비교할 값 또는 변수' : '분기 기준'}
            <textarea rows={3} maxLength={4000} value={selected.data.expression ?? ''} placeholder="{{last.total}}"
              onChange={event => edit('expression', event.target.value)} />
          </label>}
          {selected.data.kind === 'condition' && <>
            <label>비교 방식<select value={selected.data.operator ?? '=='} onChange={event => edit('operator', event.target.value)}>
              {[['==', '같음'], ['!=', '다름'], ['contains', '포함'], ['not_contains', '포함하지 않음'],
                ['>', '큼'], ['<', '작음'], ['>=', '크거나 같음'], ['<=', '작거나 같음']].map(([value, label]) =>
                <option key={value} value={value}>{label}</option>)}
            </select></label>
            <label>기준값<input maxLength={4000} value={selected.data.compareValue ?? ''}
              onChange={event => edit('compareValue', event.target.value)} /></label>
          </>}
          {selected.data.kind === 'rag_search' && <label>검색 질문
            <textarea rows={4} maxLength={4000} value={selected.data.query ?? ''} placeholder="{{input}}"
              onChange={event => edit('query', event.target.value)} />
          </label>}
          {selected.data.kind === 'router' && [['case1', '경로 1 값'], ['case2', '경로 2 값']].map(([field, label]) =>
            <label key={field}>{label}<input maxLength={200} value={selected.data[field] ?? ''}
              onChange={event => edit(field, event.target.value)} /></label>)}
          {selected.data.kind === 'human_approval' && <label>승인 요청 메시지
            <textarea rows={4} maxLength={4000} value={selected.data.approvalMessage ?? ''}
              onChange={event => edit('approvalMessage', event.target.value)} />
          </label>}
          {(selected.data.kind === 'start' || selected.data.kind === 'end') && <label>
            {selected.data.kind === 'start' ? '입력 변수' : '반환 변수'}
            <input value={selected.data.variable ?? ''} maxLength={100} onChange={event => edit('variable', event.target.value)} />
          </label>}
          {selected.data.kind === 'start' && <InputFields fields={selected.data.inputs ?? []}
            onChange={fields => edit('inputs', fields.length ? fields : undefined)} />}
          {recoverableKinds.has(selected.data.kind) && <FailureSettings data={selected.data} edit={edit} retryBlocked={retryBlocked} />}
          {!['start', 'end', 'human_approval'].includes(selected.data.kind) && <p className="muted workflow-vars">
            변수: <code>{'{{input}}'}</code> 시작 입력 · <code>{'{{input.이름}}'}</code> 입력 항목 · <code>{'{{last}}'}</code> 앞 단계 결과 · <code>{'{{3}}'}</code> #3 결과. 비우면 앞 단계 결과를 씁니다.
          </p>}
          <button type="button" className="btn btn-sm btn-danger-ghost" onClick={() => onNodesChange([{ id: selected.id, type: 'remove' }])}>
            <Trash2 size={15} />삭제
          </button>
        </fieldset> : <div className="wf-inspector-empty">
          <span className="wf-tile wf-tone-end" aria-hidden="true"><Network size={19} /></span>
          <p>캔버스에서 요소를 누르면 여기서 이름·프롬프트·실패 처리를 바꿀 수 있습니다.</p>
        </div>}
      </aside>
    </div>
    <p className="workflow-legend"><span className="wf-legend-line" aria-hidden="true" />실행 순서
      <span className="wf-legend-line dashed" aria-hidden="true" />에이전트에 연결된 모델·도구
      <span className="wf-legend-line error" aria-hidden="true" />실패 경로
      <span className="wf-legend-hint">선에 마우스를 올리면 지울 수 있습니다.</span></p>
  </>;
}

export function WorkflowEditor(props) {
  return <ReactFlowProvider><WorkflowCanvas {...props} /></ReactFlowProvider>;
}
