import React, { useCallback, useState } from 'react';
import { createPortal } from 'react-dom';
import { addEdge, applyEdgeChanges, applyNodeChanges, Background, ControlButton, Controls, Handle, Position, ReactFlow, ReactFlowProvider, useReactFlow } from '@xyflow/react';
import { Bot, Braces, Flag, GitBranch, Network, Play, Plus, Search, ShieldCheck, Split, Trash2, Wrench, X } from 'lucide-react';
import '@xyflow/react/dist/style.css';
import { autoLayoutWorkflow, branchOutputs, canConnectWorkflow, ERROR_LABEL, INPUT_NAME, inputTypes, insertSavedAgent, recoverableKinds, workflowEdge } from '../../lib/workflow-graph';

const kinds = {
  llm: { label: 'LLM', icon: Braces },
  agent: { label: '에이전트', icon: Bot },
  tool: { label: '도구', icon: Wrench },
  condition: { label: '조건문', icon: GitBranch },
  router: { label: '라우터', icon: Split },
  human_approval: { label: '사람 승인', icon: ShieldCheck },
  rag_search: { label: '사내 문서 검색', icon: Search },
  start: { label: '시작', icon: Play },
  end: { label: '종료', icon: Flag },
};
const MIME = 'application/x-argus-workflow';
const fitOptions = { maxZoom: 1.1, padding: 0.18 };

function WorkflowNode({ id, data, selected }) {
  const { kind, name } = data;
  const { label, icon: Icon } = kinds[kind];
  return <div className={`workflow-node workflow-node-${kind}${selected ? ' selected' : ''}`}>
    {kind !== 'start' && <Handle type="target" id="in" position={Position.Left} aria-label="실행 입력" />}
    {kind !== 'end' && !branchOutputs[kind] && <Handle type="source" id="out" position={Position.Right} aria-label="실행 출력" />}
    {(kind === 'llm' || kind === 'tool') && <Handle type="source" id="resource" position={Position.Top}
      className="workflow-resource-handle" aria-label={kind === 'llm' ? '모델 연결' : '도구 연결'} />}
    <small><Icon size={14} aria-hidden="true" />{label}<span className="workflow-node-id">#{id}</span></small>
    <strong>{name || label}</strong>
    {data.description && <span className="workflow-item-description" title={data.description}>{data.description}</span>}
    {branchOutputs[kind] && <div className="workflow-branch-ports">
      {branchOutputs[kind].map(([id, title]) => <div key={id}>
        <span>{title}</span><Handle type="source" id={id} position={Position.Right} aria-label={title + ' 출력'} />
      </div>)}
    </div>}
    {data.onError === 'branch' && recoverableKinds.has(kind) && <div className="workflow-branch-ports workflow-error-port">
      <div><span>{ERROR_LABEL}</span><Handle type="source" id="error" position={Position.Right} aria-label="실패 출력" /></div>
    </div>}
    {kind === 'agent' && <div className="workflow-node-ports"><span>모델</span><span>도구</span></div>}
    {kind === 'agent' && <>
      <Handle type="target" id="model" position={Position.Bottom} style={{ left: '32%' }}
        className="workflow-resource-handle" aria-label="모델 입력" />
      <Handle type="target" id="tool" position={Position.Bottom} style={{ left: '72%' }}
        className="workflow-resource-handle" aria-label="도구 입력" />
    </>}
  </div>;
}

const nodeTypes = { workflow: WorkflowNode };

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
    if (node.data.kind !== 'tool') return status ? { ...node, className: 'run-' + status } : node;
    const available = tools.find(item => item.name === node.data.toolName);
    return { ...node, className: status ? 'run-' + status : node.className,
      data: { ...node.data, name: available ? node.data.name : '사용할 수 없는 도구', description: available?.description } };
  });

  const resources = selected?.data.kind === 'agent'
    ? graph.edges.filter(edge => edge.target === selected.id && edge.sourceHandle === 'resource')
      .map(edge => graph.nodes.find(node => node.id === edge.source)).filter(Boolean)
    : [];
  // 서버와 같은 규칙: 쓰기·발송(read 가 아닌) 도구를 쓰면 재시도하지 않는다. 모르는 도구는 쓰기로 본다
  const writes = name => (tools.find(item => item.name === name)?.effect ?? 'write') !== 'read';
  const retryBlocked = selected?.data.kind === 'tool' ? writes(selected.data.toolName)
    : selected?.data.kind === 'agent' ? resources.some(node => node.data.kind === 'tool' && writes(node.data.toolName)) : false;
  function paletteButton(kind) {
    const Icon = kinds[kind].icon;
    return <button key={kind} type="button" className="wf-add" draggable
      onDragStart={event => {
        event.dataTransfer.setData(MIME, kind);
        event.dataTransfer.effectAllowed = 'copy';
      }} onClick={() => addNode(kind)}>
      <Icon size={16} />{kinds[kind].label}<Plus className="workflow-add-icon" size={14} />
    </button>;
  }

  return <>
    {paletteHost && createPortal(
      <section className="workflow-palette" aria-label="워크플로 구성 요소" inert={busy || undefined}>
        <h2>구성 요소</h2>
        {paletteButton('llm')}
        {paletteButton('agent')}
        <label>저장된 단일 에이전트
          <select value={savedAgent?.agent_id ?? ''} disabled={!agents.length} onChange={event => setAgentId(event.target.value)}>
            {!agents.length && <option value="">가져올 에이전트 없음</option>}
            {agents.map(item => <option key={item.agent_id} value={item.agent_id}>{item.name}</option>)}
          </select>
        </label>
        {savedAgent && <button type="button" className="wf-add" draggable onClick={() => addSavedAgent(savedAgent)}
          aria-label={savedAgent.name + ' 배치'} onDragStart={event => {
            event.dataTransfer.setData(MIME, 'saved-agent');
            event.dataTransfer.setData('text/plain', savedAgent.agent_id);
            event.dataTransfer.effectAllowed = 'copy';
          }}>
          <Bot size={16} /><span className="workflow-palette-item"><strong>{savedAgent.name}</strong>
            {savedAgent.description && <small className="workflow-item-description" title={savedAgent.description}>{savedAgent.description}</small>}
          </span><Plus className="workflow-add-icon" size={14} />
        </button>}
        <label>사용 가능한 도구
          <select value={tool?.name ?? ''} disabled={!tools.length} onChange={event => setToolName(event.target.value)}>
            {!tools.length && <option value="">도구 없음</option>}
            {tools.map(item => <option key={item.name} value={item.name}>{item.display_name}</option>)}
          </select>
        </label>
        {tool && <button type="button" className="wf-add" draggable onClick={() => addNode('tool')}
          aria-label={tool.display_name + ' 배치'} onDragStart={event => {
            event.dataTransfer.setData(MIME, 'tool');
            event.dataTransfer.setData('text/plain', tool.name);
            event.dataTransfer.effectAllowed = 'copy';
          }}>
          <Wrench size={16} /><span className="workflow-palette-item"><strong>{tool.display_name}</strong>
            {tool.description && <small className="workflow-item-description" title={tool.description}>{tool.description}</small>}
          </span><Plus className="workflow-add-icon" size={14} />
        </button>}
        {canSearchDocs && paletteButton('rag_search')}
        {paletteButton('condition')}
        {paletteButton('router')}
        {paletteButton('human_approval')}
        {paletteButton('start')}
        {paletteButton('end')}
      </section>, paletteHost)}
    <div className="workflow-editor card">
      <section className="workflow-canvas" aria-label="워크플로 캔버스" onDrop={onDrop} onDragOver={event => {
        if (!event.dataTransfer.types.includes(MIME)) return;
        event.preventDefault();
        event.dataTransfer.dropEffect = 'copy';
      }}>
        <ReactFlow nodes={statusNodes} edges={graph.edges} nodeTypes={nodeTypes}
          nodesDraggable={!readOnly} nodesConnectable={!readOnly}
          deleteKeyCode={readOnly ? null : ['Backspace', 'Delete']}
          onNodesChange={onNodesChange} onEdgesChange={onEdgesChange} onConnect={onConnect}
          isValidConnection={connection => canConnectWorkflow(graph, connection)}
          fitView fitViewOptions={fitOptions} colorMode={theme}>
          <Background />
          <Controls showInteractive={false}>
            <ControlButton title="자동 정렬" aria-label="자동 정렬" disabled={readOnly || busy || !graph.nodes.length}
              onClick={() => {
                setGraph(autoLayoutWorkflow);
                requestAnimationFrame(() => fitView({ ...fitOptions, duration: 220 }));
              }}><Network size={14} /></ControlButton>
          </Controls>
        </ReactFlow>
      </section>
      <aside className="workflow-inspector" aria-label="구성 요소 설정">
        <h2>구성 요소 설정</h2>
        {selected ? <fieldset className="workflow-inspector-fields" disabled={readOnly}>
          <label>이름<input value={selected.data.name} maxLength={100} onChange={event => edit('name', event.target.value)} /></label>
          {selected.data.kind === 'agent' && <>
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
        </fieldset> : <p className="muted">캔버스에서 요소를 선택하세요.</p>}
      </aside>
    </div>
    <p className="workflow-legend">실선은 실행 순서, 점선은 에이전트에 연결된 모델·도구입니다.</p>
  </>;
}

export function WorkflowEditor(props) {
  return <ReactFlowProvider><WorkflowCanvas {...props} /></ReactFlowProvider>;
}
