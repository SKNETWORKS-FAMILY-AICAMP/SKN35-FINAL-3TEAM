import React, { useCallback, useState } from 'react';
import { createPortal } from 'react-dom';
import { addEdge, applyEdgeChanges, applyNodeChanges, Background, ControlButton, Controls, Handle, Position, ReactFlow, ReactFlowProvider, useReactFlow } from '@xyflow/react';
import { Bot, Braces, CircleAlert, CircleCheck, Clock, Flag, GitBranch, LoaderCircle, Network, Play, Plus, Search, ShieldCheck, Split, Trash2, Wrench, X } from 'lucide-react';
import '@xyflow/react/dist/style.css';
import { t, tc, tf } from './i18n';
import { autoLayoutWorkflow, branchOutputs, canConnectWorkflow, ERROR_LABEL, INPUT_NAME, inputTypes, insertSavedAgent, recoverableKinds, workflowEdge } from './workflow-graph';

// color: 종류별 색 (아이콘 칸·연결점). desc: 구성 요소 목록에 보이는 한 줄 설명
const kinds = {
  llm: { label: 'LLM', icon: Braces, color: '#7c5cff', desc: '프롬프트로 LLM 한 번 호출' },
  agent: { label: '에이전트', icon: Bot, color: '#db2777', desc: '모델·도구를 연결해 일을 맡김' },
  tool: { label: '도구', icon: Wrench, color: '#2563eb', desc: '등록된 도구 실행' },
  condition: { label: '조건문', icon: GitBranch, color: '#0891b2', desc: '조건이 맞으면 참, 아니면 거짓 경로' },
  router: { label: '라우터', icon: Split, color: '#0d9488', desc: '값에 따라 경로를 고름' },
  human_approval: { label: '사람 승인', icon: ShieldCheck, color: '#d97706', desc: '사람이 승인해야 다음으로 진행' },
  rag_search: { label: '사내 문서 검색', icon: Search, color: '#059669', desc: '사내 문서에서 관련 내용 검색' },
  start: { label: '시작', icon: Play, color: '#16a34a', desc: '실행 입력이 들어오는 곳' },
  end: { label: '종료', icon: Flag, color: '#64748b', desc: '최종 결과를 돌려줌' },
};
const MIME = 'application/x-argus-workflow';
const fitOptions = { maxZoom: 1.1, padding: 0.18 };
const kindStyle = kind => ({ '--kind': kinds[kind].color });

// 실행 상태 표시 (실행 패널이 넘겨준 상태만. 저장하는 그래프에는 없음)
const statusIcons = {
  running: [LoaderCircle, '실행 중', 'spin'], waiting: [Clock, '승인 대기', ''], done: [CircleCheck, '완료', ''],
  denied: [CircleAlert, '막힘', ''], error: [CircleAlert, '실패', ''],
};

// 카드 아래 한 줄 요약: 설정한 내용 중 가장 알아보기 쉬운 것
function nodeSummary(data) {
  switch (data.kind) {
    case 'llm': return data.prompt;
    case 'rag_search': return data.query;
    case 'condition': return data.expression && [data.expression, data.operator ?? '==', data.compareValue].filter(Boolean).join(' ');
    case 'router': return data.expression;
    case 'human_approval': return data.approvalMessage;
    case 'start': return data.inputs?.length ? data.inputs.map(field => field.label || field.name).join(', ') : `{{${data.variable || 'input'}}}`;
    case 'end': return `{{${data.variable || 'output'}}}`;
    default: return data.description;
  }
}

function WorkflowNode({ id, data, selected }) {
  const { kind, name } = data;
  const { label, icon: Icon } = kinds[kind];
  // 설정 내용이 없으면 종류 이름을 한 줄로 보여 준다
  const summary = nodeSummary(data) || tc(label, 'single');
  const [StatusIcon, statusLabel, statusClass] = statusIcons[data.runStatus] ?? [];
  return <div className={`workflow-node workflow-node-${kind}${selected ? ' selected' : ''}`} style={kindStyle(kind)}>
    {kind !== 'start' && <Handle type="target" id="in" position={Position.Left} aria-label={t('실행 입력')} />}
    {kind !== 'end' && !branchOutputs[kind] && <Handle type="source" id="out" position={Position.Right} aria-label={t('실행 출력')} />}
    {(kind === 'llm' || kind === 'tool') && <Handle type="source" id="resource" position={Position.Top}
      className="workflow-resource-handle" aria-label={t(kind === 'llm' ? '모델 연결' : '도구 연결')} />}
    <div className="workflow-node-head">
      <span className="workflow-node-icon" title={tc(label, 'single')}><Icon size={15} strokeWidth={2.2} aria-hidden="true" /></span>
      <strong className="workflow-node-title">{name || t(label)}</strong>
      {StatusIcon ? <StatusIcon size={16} className={`workflow-node-status ${data.runStatus} ${statusClass}`}
        role="img" aria-label={t(statusLabel)} /> : <span className="workflow-node-id">#{id}</span>}
    </div>
    <span className="workflow-node-summary" title={summary}>{summary}</span>
    {branchOutputs[kind] && <div className="workflow-branch-ports">
      {branchOutputs[kind].map(([id, title]) => <div key={id}>
        <span>{t(title)}</span><Handle type="source" id={id} position={Position.Right} aria-label={tf('{name} 출력', { name: t(title) })} />
      </div>)}
    </div>}
    {data.onError === 'branch' && recoverableKinds.has(kind) && <div className="workflow-branch-ports workflow-error-port">
      <div><span>{t(ERROR_LABEL)}</span><Handle type="source" id="error" position={Position.Right} aria-label={t('실패 출력')} /></div>
    </div>}
    {kind === 'agent' && <div className="workflow-node-ports"><span>{t('모델')}</span><span>{t('도구')}</span></div>}
    {kind === 'agent' && <>
      <Handle type="target" id="model" position={Position.Bottom} style={{ left: '32%' }}
        className="workflow-resource-handle" aria-label={t('모델 입력')} />
      <Handle type="target" id="tool" position={Position.Bottom} style={{ left: '72%' }}
        className="workflow-resource-handle" aria-label={t('도구 입력')} />
    </>}
  </div>;
}

const nodeTypes = { workflow: WorkflowNode };

// 실패 처리 (LLM·문서 검색·도구·에이전트). 쓰기·발송 도구는 같은 일을 두 번 할 수 있어 서버가 재시도하지 않는다
function FailureSettings({ data, edit, retryBlocked }) {
  return <fieldset className="workflow-inputs">
    <legend>{t('실패 처리')}</legend>
    <div className="workflow-input-row">
      <label>{t('재시도')}<select value={data.retries ?? 0} disabled={retryBlocked}
        onChange={event => edit('retries', Number(event.target.value) || undefined)}>
        {[0, 1, 2, 3].map(n => <option key={n} value={n}>{n ? tf('{n}번', { n }) : t('안 함')}</option>)}
      </select></label>
      <label>{t('제한 시간(초)')}<input type="number" min={1} max={600} placeholder={t('없음')} value={data.timeoutSec ?? ''}
        onChange={event => {
          const value = Math.round(Number(event.target.value));
          edit('timeoutSec', value >= 1 ? Math.min(value, 600) : undefined);
        }} /></label>
    </div>
    {retryBlocked && <small className="muted">{t('쓰기·발송 도구를 쓰는 요소는 중복 실행을 막으려고 재시도하지 않습니다.')}</small>}
    <label>{t('끝내 실패하면')}<select value={data.onError ?? 'stop'} onChange={event => edit('onError', event.target.value)}>
      <option value="stop">{t('실행 멈춤')}</option>
      <option value="default">{t('대체값으로 계속')}</option>
      <option value="branch">{t('실패 경로로 계속')}</option>
    </select></label>
    {data.onError === 'default' && <label>{t('대체값')}<textarea rows={2} maxLength={4000} value={data.fallback ?? ''}
      placeholder={t('예: 조회하지 못했습니다.')} onChange={event => edit('fallback', event.target.value)} /></label>}
    {data.onError === 'branch' && <small className="muted">{t("요소 오른쪽의 '실패' 출력을 다음 요소에 연결하세요. 오류 내용이 결과로 넘어갑니다.")}</small>}
    <small className="muted">{t('권한 거부·승인 반려는 실패가 아니라 막힘이라 넘어가지 않습니다.')}</small>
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
    <legend>{t('입력 항목')}</legend>
    {!fields.length && <p className="muted">{t('실행할 때 받을 값(고객번호, 기준일 등)을 정의하세요.')}</p>}
    {fields.map((field, index) => {
      const badName = !INPUT_NAME.test(field.name) || names.indexOf(field.name) !== index;
      return <div key={index} className="workflow-input-field">
        <div className="workflow-input-row">
          <label>{t('표시 이름')}<input maxLength={100} value={field.label ?? ''} placeholder={t('고객번호')}
            onChange={event => update(index, { label: event.target.value })} /></label>
          <button type="button" className="quiet icon" aria-label={tf('{name} 항목 삭제', { name: field.label || field.name })}
            onClick={() => onChange(fields.filter((_, i) => i !== index))}><X size={15} /></button>
        </div>
        <div className="workflow-input-row">
          <label>{t('변수 이름')}<input maxLength={40} value={field.name} aria-invalid={badName || undefined}
            onChange={event => update(index, { name: event.target.value.replace(/\s/g, '_') })} /></label>
          <label>{t('형식')}<select value={field.type ?? 'text'} onChange={event => {
            const type = event.target.value;
            update(index, type === 'select' ? { type, options: field.options?.length ? field.options : ['선택 1'] }
              : { type, options: undefined });
          }}>{inputTypes.map(([value, label]) => <option key={value} value={value}>{t(label)}</option>)}</select></label>
        </div>
        {field.type === 'select' && <label>{t('선택지 (쉼표로 구분)')}<input maxLength={1000}
          value={(field.options ?? []).join(', ')}
          onChange={event => update(index, { options: event.target.value.split(',').map(item => item.trim()).filter(Boolean) })} /></label>}
        <label className="checkbox"><input type="checkbox" checked={!!field.required}
          onChange={event => update(index, { required: event.target.checked })} />{t('필수')}</label>
        {badName ? <small className="error">{t('영문으로 시작하고 영문·숫자·_ 만, 겹치지 않게 써 주세요.')}</small>
          : <small className="muted">{t('사용:')} <code>{`{{input.${field.name}}}`}</code></small>}
      </div>;
    })}
    <button type="button" className="quiet" disabled={fields.length >= 20} onClick={add}><Plus size={15} />{t('항목 추가')}</button>
  </fieldset>;
}

function WorkflowCanvas({ graph, setGraph, tools, agents = [], theme, paletteHost, busy, readOnly = false, statuses = {} }) {
  const { fitView, screenToFlowPosition } = useReactFlow();
  const [toolName, setToolName] = useState('');
  const [agentId, setAgentId] = useState('');
  const selected = graph.nodes.find(node => node.selected);
  const tool = tools.find(item => item.name === toolName) ?? tools[0];
  const selectedTool = selected?.data.kind === 'tool' ? tools.find(item => item.name === selected.data.toolName) : null;
  const savedAgent = agents.find(item => item.agent_id === agentId) ?? agents[0];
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
    if (node.data.kind !== 'tool') return status ? { ...node, className: 'run-' + status, data: { ...node.data, runStatus: status } } : node;
    const available = tools.find(item => item.name === node.data.toolName);
    return { ...node, className: status ? 'run-' + status : node.className,
      data: { ...node.data, runStatus: status, name: available ? node.data.name : t('사용할 수 없는 도구'), description: available?.description } };
  });

  // 선 이름표(경로 1·승인·실패)는 그릴 때만 번역한다. 저장하는 그래프에는 넣지 않는다
  const labeledEdges = graph.edges.map(edge => edge.label ? { ...edge, label: t(edge.label) } : edge);

  const resources = selected?.data.kind === 'agent'
    ? graph.edges.filter(edge => edge.target === selected.id && edge.sourceHandle === 'resource')
      .map(edge => graph.nodes.find(node => node.id === edge.source)).filter(Boolean)
    : [];
  // 서버와 같은 규칙: 쓰기·발송(read 가 아닌) 도구를 쓰면 재시도하지 않는다. 모르는 도구는 쓰기로 본다
  const writes = name => (tools.find(item => item.name === name)?.effect ?? 'write') !== 'read';
  const retryBlocked = selected?.data.kind === 'tool' ? writes(selected.data.toolName)
    : selected?.data.kind === 'agent' ? resources.some(node => node.data.kind === 'tool' && writes(node.data.toolName)) : false;
  // 구성 요소 목록 한 줄: 색 아이콘 칸 + 이름 + 한 줄 설명. 누르면 추가, 끌어서 캔버스에 놓아도 추가
  function paletteRow({ kind, icon, title, sub, label, onClick, onDragStart }) {
    const Icon = icon ?? kinds[kind].icon;
    return <button type="button" className="workflow-add" style={kindStyle(kind)} draggable
      aria-label={label} onClick={onClick} onDragStart={onDragStart}>
      <span className="workflow-add-tile"><Icon size={15} strokeWidth={2.2} aria-hidden="true" /></span>
      <span className="workflow-palette-item"><strong>{title}</strong>
        {sub && <small className="workflow-item-description" title={sub}>{sub}</small>}
      </span><Plus className="workflow-add-icon" size={14} aria-hidden="true" />
    </button>;
  }
  function paletteButton(kind) {
    return <React.Fragment key={kind}>{paletteRow({
      kind, title: t(kinds[kind].label), sub: t(kinds[kind].desc), onClick: () => addNode(kind),
      onDragStart: event => {
        event.dataTransfer.setData(MIME, kind);
        event.dataTransfer.effectAllowed = 'copy';
      },
    })}</React.Fragment>;
  }

  return <>
    {paletteHost && createPortal(
      <section className="workflow-palette" aria-label={t('워크플로 구성 요소')} inert={busy || undefined}>
        <h2>{t('구성 요소')}</h2>
        <h3>{tc('기본', 'palette')}</h3>
        {paletteButton('llm')}
        {paletteButton('agent')}
        {canSearchDocs && paletteButton('rag_search')}
        <h3>{t('저장된 단일 에이전트')}</h3>
        <select value={savedAgent?.agent_id ?? ''} disabled={!agents.length} aria-label={t('저장된 단일 에이전트')}
          onChange={event => setAgentId(event.target.value)}>
          {!agents.length && <option value="">{t('가져올 에이전트 없음')}</option>}
          {agents.map(item => <option key={item.agent_id} value={item.agent_id}>{item.name}</option>)}
        </select>
        {savedAgent && paletteRow({
          kind: 'agent', title: savedAgent.name, sub: savedAgent.description, label: tf('{name} 배치', { name: savedAgent.name }),
          onClick: () => addSavedAgent(savedAgent),
          onDragStart: event => {
            event.dataTransfer.setData(MIME, 'saved-agent');
            event.dataTransfer.setData('text/plain', savedAgent.agent_id);
            event.dataTransfer.effectAllowed = 'copy';
          },
        })}
        <h3>{t('사용 가능한 도구')}</h3>
        <select value={tool?.name ?? ''} disabled={!tools.length} aria-label={t('사용 가능한 도구')}
          onChange={event => setToolName(event.target.value)}>
          {!tools.length && <option value="">{t('도구 없음')}</option>}
          {tools.map(item => <option key={item.name} value={item.name}>{item.display_name}</option>)}
        </select>
        {tool && paletteRow({
          kind: 'tool', title: tool.display_name, sub: tool.description, label: tf('{name} 배치', { name: tool.display_name }),
          onClick: () => addNode('tool'),
          onDragStart: event => {
            event.dataTransfer.setData(MIME, 'tool');
            event.dataTransfer.setData('text/plain', tool.name);
            event.dataTransfer.effectAllowed = 'copy';
          },
        })}
        <h3>{t('논리')}</h3>
        {paletteButton('condition')}
        {paletteButton('router')}
        <h3>{t('흐름')}</h3>
        {paletteButton('human_approval')}
        {paletteButton('start')}
        {paletteButton('end')}
      </section>, paletteHost)}
    <div className="workflow-editor panel">
      <section className="workflow-canvas" aria-label={t('워크플로 캔버스')} onDrop={onDrop} onDragOver={event => {
        if (!event.dataTransfer.types.includes(MIME)) return;
        event.preventDefault();
        event.dataTransfer.dropEffect = 'copy';
      }}>
        <ReactFlow nodes={statusNodes} edges={labeledEdges} nodeTypes={nodeTypes}
          nodesDraggable={!readOnly} nodesConnectable={!readOnly}
          deleteKeyCode={readOnly ? null : ['Backspace', 'Delete']}
          onNodesChange={onNodesChange} onEdgesChange={onEdgesChange} onConnect={onConnect}
          isValidConnection={connection => canConnectWorkflow(graph, connection)}
          fitView fitViewOptions={fitOptions} colorMode={theme}>
          <Background gap={18} size={1.4} />
          <Controls showInteractive={false}>
            <ControlButton title={t('자동 정렬')} aria-label={t('자동 정렬')} disabled={readOnly || busy || !graph.nodes.length}
              onClick={() => {
                setGraph(autoLayoutWorkflow);
                requestAnimationFrame(() => fitView({ ...fitOptions, duration: 220 }));
              }}><Network size={14} /></ControlButton>
          </Controls>
        </ReactFlow>
      </section>
      <aside className="workflow-inspector" aria-label={t('구성 요소 설정')}>
        {selected ? <div className="workflow-inspector-head" style={kindStyle(selected.data.kind)}>
          <span className="workflow-node-icon">{React.createElement(kinds[selected.data.kind].icon, { size: 17, strokeWidth: 2.2, 'aria-hidden': true })}</span>
          <h2>{tc(kinds[selected.data.kind].label, 'single')}</h2>
          <span className="workflow-node-id">#{selected.id}</span>
          {!readOnly && <button type="button" className="workflow-inspector-delete" title={t('삭제')} aria-label={t('삭제')}
            onClick={() => onNodesChange([{ id: selected.id, type: 'remove' }])}><Trash2 size={16} /></button>}
        </div> : <h2>{t('구성 요소 설정')}</h2>}
        {selected ? <fieldset className="workflow-inspector-fields" disabled={readOnly}>
          <label>{t('이름')}<input value={selected.data.name} maxLength={100} onChange={event => edit('name', event.target.value)} /></label>
          {selected.data.kind === 'agent' && <>
            <label>{t('설명')}<textarea rows={2} maxLength={1000} value={selected.data.description ?? ''}
              onChange={event => edit('description', event.target.value)} /></label>
            <label>{t('시스템 프롬프트')}<textarea rows={6} maxLength={4000} value={selected.data.systemPrompt ?? ''}
              onChange={event => edit('systemPrompt', event.target.value)} /></label>
            <label>{t('에이전트에게 줄 입력')}<textarea rows={3} maxLength={4000} value={selected.data.prompt ?? ''} placeholder="{{last}}"
              onChange={event => edit('prompt', event.target.value)} /></label>
            <dl className="workflow-resources">
              <dt>{t('연결 모델')}</dt><dd>{resources.find(node => node.data.kind === 'llm')?.data.name || t('연결 없음')}</dd>
              <dt>{t('연결 도구')}</dt><dd>{resources.filter(node => node.data.kind === 'tool')
                .map(node => tools.find(item => item.name === node.data.toolName)?.display_name ?? t('사용할 수 없는 도구'))
                .join(', ') || t('연결 없음')}</dd>
            </dl>
          </>}
          {selected.data.kind === 'llm' && <>
            <p className="muted">{t('모델 · 서버 기본 모델')}</p>
            <label>{t('프롬프트')}<textarea rows={5} maxLength={4000} value={selected.data.prompt ?? ''} placeholder="{{last}}"
              onChange={event => edit('prompt', event.target.value)} /></label>
          </>}
          {selected.data.kind === 'tool' && <>
            <p>{tc('도구', 'single')} · {selectedTool?.display_name ?? t('사용할 수 없는 도구')}</p>
            <p className="muted">{selectedTool?.description}</p>
            <label>{t('도구 인자 매핑')}<textarea rows={4} maxLength={4000} value={selected.data.argumentsTemplate ?? ''}
              placeholder={'{"thread_id":"{{last.threads[0].thread_id}}"}'}
              onChange={event => edit('argumentsTemplate', event.target.value)} /></label>
            <p className="muted">{t('인자를 JSON으로 지정하면 입력 문장 대신 이 값을 사용합니다. 매핑에는 LLM을 호출하지 않습니다.')}</p>
            <label>{t('도구에 넘길 입력')}<textarea rows={3} maxLength={4000} value={selected.data.prompt ?? ''} placeholder="{{last}}"
              onChange={event => edit('prompt', event.target.value)} /></label>
          </>}
          {(selected.data.kind === 'condition' || selected.data.kind === 'router') && <label>
            {t(selected.data.kind === 'condition' ? '비교할 값 또는 변수' : '분기 기준')}
            <textarea rows={3} maxLength={4000} value={selected.data.expression ?? ''} placeholder="{{last.total}}"
              onChange={event => edit('expression', event.target.value)} />
          </label>}
          {selected.data.kind === 'condition' && <>
            <label>{t('비교 방식')}<select value={selected.data.operator ?? '=='} onChange={event => edit('operator', event.target.value)}>
              {[['==', '같음'], ['!=', '다름'], ['contains', '포함'], ['not_contains', '포함하지 않음'],
                ['>', '큼'], ['<', '작음'], ['>=', '크거나 같음'], ['<=', '작거나 같음']].map(([value, label]) =>
                <option key={value} value={value}>{t(label)}</option>)}
            </select></label>
            <label>{t('기준값')}<input maxLength={4000} value={selected.data.compareValue ?? ''}
              onChange={event => edit('compareValue', event.target.value)} /></label>
          </>}
          {selected.data.kind === 'rag_search' && <label>{t('검색 질문')}
            <textarea rows={4} maxLength={4000} value={selected.data.query ?? ''} placeholder="{{input}}"
              onChange={event => edit('query', event.target.value)} />
          </label>}
          {selected.data.kind === 'router' && [['case1', '경로 1 값'], ['case2', '경로 2 값']].map(([field, label]) =>
            <label key={field}>{t(label)}<input maxLength={200} value={selected.data[field] ?? ''}
              onChange={event => edit(field, event.target.value)} /></label>)}
          {selected.data.kind === 'human_approval' && <label>{t('승인 요청 메시지')}
            <textarea rows={4} maxLength={4000} value={selected.data.approvalMessage ?? ''}
              onChange={event => edit('approvalMessage', event.target.value)} />
          </label>}
          {(selected.data.kind === 'start' || selected.data.kind === 'end') && <label>
            {t(selected.data.kind === 'start' ? '입력 변수' : '반환 변수')}
            <input value={selected.data.variable ?? ''} maxLength={100} onChange={event => edit('variable', event.target.value)} />
          </label>}
          {selected.data.kind === 'start' && <InputFields fields={selected.data.inputs ?? []}
            onChange={fields => edit('inputs', fields.length ? fields : undefined)} />}
          {recoverableKinds.has(selected.data.kind) && <FailureSettings data={selected.data} edit={edit} retryBlocked={retryBlocked} />}
          {!['start', 'end', 'human_approval'].includes(selected.data.kind) && <p className="muted workflow-vars">
            {t('변수:')} <code>{'{{input}}'}</code> {t('시작 입력')} · <code>{t('{{input.이름}}')}</code> {t('입력 항목')} · <code>{'{{last}}'}</code> {t('앞 단계 결과')} · <code>{'{{3}}'}</code> {t('#3 결과.')} {t('비우면 앞 단계 결과를 씁니다.')}
          </p>}
        </fieldset> : <p className="muted">{t('캔버스에서 요소를 선택하세요.')}</p>}
      </aside>
    </div>
    <p className="muted workflow-legend">{t('실선은 실행 순서, 점선은 에이전트에 연결된 모델·도구입니다.')}</p>
  </>;
}

export function WorkflowEditor(props) {
  return <ReactFlowProvider><WorkflowCanvas {...props} /></ReactFlowProvider>;
}
