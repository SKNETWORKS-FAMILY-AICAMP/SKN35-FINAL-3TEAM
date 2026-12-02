import React, { useCallback, useState } from 'react';
import { createPortal } from 'react-dom';
import { addEdge, applyEdgeChanges, applyNodeChanges, Background, Controls, Handle, Position, ReactFlow, ReactFlowProvider, useReactFlow } from '@xyflow/react';
import { Bot, Braces, Flag, GitBranch, Play, Plus, Search, ShieldCheck, Split, Trash2, Wrench } from 'lucide-react';
import '@xyflow/react/dist/style.css';
import { branchOutputs, canConnectWorkflow, workflowEdge } from './workflow-graph';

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

function WorkflowNode({ data, selected }) {
  const { kind, name } = data;
  const { label, icon: Icon } = kinds[kind];
  return <div className={`workflow-node workflow-node-${kind}${selected ? ' selected' : ''}`}>
    {kind !== 'start' && <Handle type="target" id="in" position={Position.Left} aria-label="실행 입력" />}
    {kind !== 'end' && !branchOutputs[kind] && <Handle type="source" id="out" position={Position.Right} aria-label="실행 출력" />}
    {(kind === 'llm' || kind === 'tool') && <Handle type="source" id="resource" position={Position.Top}
      className="workflow-resource-handle" aria-label={kind === 'llm' ? '모델 연결' : '도구 연결'} />}
    <small><Icon size={14} aria-hidden="true" />{label}</small>
    <strong>{name || label}</strong>
    {branchOutputs[kind] && <div className="workflow-branch-ports">
      {branchOutputs[kind].map(([id, title]) => <div key={id}>
        <span>{title}</span><Handle type="source" id={id} position={Position.Right} aria-label={title + ' 출력'} />
      </div>)}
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

function WorkflowCanvas({ graph, setGraph, tools, theme, paletteHost, busy }) {
  const { screenToFlowPosition } = useReactFlow();
  const [toolName, setToolName] = useState('');
  const selected = graph.nodes.find(node => node.selected);
  const tool = tools.find(item => item.name === toolName) ?? tools[0];
  const selectedTool = selected?.data.kind === 'tool' ? tools.find(item => item.name === selected.data.toolName) : null;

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
    if (!Object.hasOwn(kinds, kind) || (kind === 'tool' && !catalogTool)) return;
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

  function onDrop(event) {
    event.preventDefault();
    const kind = event.dataTransfer.getData(MIME);
    if (!kind) return;
    const registeredTool = tools.find(item => item.name === event.dataTransfer.getData('text/plain'));
    if (kind === 'tool' && !registeredTool) return;
    addNode(kind, screenToFlowPosition({ x: event.clientX, y: event.clientY }), registeredTool);
  }

  function edit(field, value) {
    setGraph(previous => ({ ...previous, nodes: previous.nodes.map(node => node.id === selected.id
      ? { ...node, data: { ...node.data, [field]: value } } : node) }));
  }

  const resources = selected?.data.kind === 'agent'
    ? graph.edges.filter(edge => edge.target === selected.id && edge.sourceHandle === 'resource')
      .map(edge => graph.nodes.find(node => node.id === edge.source)).filter(Boolean)
    : [];
  function paletteButton(kind) {
    const Icon = kinds[kind].icon;
    return <button key={kind} type="button" className="quiet workflow-add" draggable={kind !== 'tool' || !!tool}
      disabled={kind === 'tool' && !tool}
      onDragStart={event => {
        event.dataTransfer.setData(MIME, kind);
        if (kind === 'tool') event.dataTransfer.setData('text/plain', tool.name);
        event.dataTransfer.effectAllowed = 'copy';
      }} onClick={() => addNode(kind)}>
      <Icon size={16} />{kind === 'tool' ? '도구 배치' : kinds[kind].label}<Plus className="workflow-add-icon" size={14} />
    </button>;
  }

  return <>
    {paletteHost && createPortal(
      <section className="workflow-palette" aria-label="워크플로 구성 요소" inert={busy || undefined}>
        <h2>구성 요소</h2>
        {paletteButton('llm')}
        {paletteButton('agent')}
        <label>등록된 도구
          <select value={tool?.name ?? ''} disabled={!tools.length} onChange={event => setToolName(event.target.value)}>
            {!tools.length && <option value="">도구 없음</option>}
            {tools.map(item => <option key={item.name} value={item.name}>{item.display_name}</option>)}
          </select>
        </label>
        {paletteButton('tool')}
        {paletteButton('rag_search')}
        {paletteButton('condition')}
        {paletteButton('router')}
        {paletteButton('human_approval')}
        {paletteButton('start')}
        {paletteButton('end')}
      </section>, paletteHost)}
    <div className="workflow-editor panel">
      <section className="workflow-canvas" aria-label="워크플로 캔버스" onDrop={onDrop} onDragOver={event => {
        if (!event.dataTransfer.types.includes(MIME)) return;
        event.preventDefault();
        event.dataTransfer.dropEffect = 'copy';
      }}>
        <ReactFlow nodes={graph.nodes} edges={graph.edges} nodeTypes={nodeTypes}
          deleteKeyCode={['Backspace', 'Delete']}
          onNodesChange={onNodesChange} onEdgesChange={onEdgesChange} onConnect={onConnect}
          isValidConnection={connection => canConnectWorkflow(graph, connection)}
          fitView fitViewOptions={fitOptions} colorMode={theme}>
          <Background />
          <Controls showInteractive={false} />
        </ReactFlow>
      </section>
      <aside className="workflow-inspector" aria-label="구성 요소 설정">
        <h2>구성 요소 설정</h2>
        {selected ? <>
          <label>이름<input value={selected.data.name} maxLength={100} onChange={event => edit('name', event.target.value)} /></label>
          {selected.data.kind === 'agent' && <>
            <label>시스템 프롬프트<textarea rows={6} maxLength={4000} value={selected.data.systemPrompt ?? ''}
              onChange={event => edit('systemPrompt', event.target.value)} /></label>
            <dl className="workflow-resources">
              <dt>연결 모델</dt><dd>{resources.find(node => node.data.kind === 'llm')?.data.name || '연결 없음'}</dd>
              <dt>연결 도구</dt><dd>{resources.filter(node => node.data.kind === 'tool').map(node => node.data.name).join(', ') || '연결 없음'}</dd>
            </dl>
          </>}
          {selected.data.kind === 'llm' && <>
            <p className="muted">모델 · 서버 기본 모델</p>
            <label>프롬프트<textarea rows={5} maxLength={4000} value={selected.data.prompt ?? ''} onChange={event => edit('prompt', event.target.value)} /></label>
          </>}
          {selected.data.kind === 'tool' && <>
            <p>도구 · {selectedTool?.display_name ?? selected.data.toolName}</p>
            <p className="muted">{selectedTool?.description}</p>
          </>}
          {(selected.data.kind === 'condition' || selected.data.kind === 'router') && <label>
            {selected.data.kind === 'condition' ? '비교할 값 또는 변수' : '분기 기준'}
            <textarea rows={3} maxLength={4000} value={selected.data.expression ?? ''}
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
          <button type="button" className="quiet danger" onClick={() => onNodesChange([{ id: selected.id, type: 'remove' }])}>
            <Trash2 size={15} />삭제
          </button>
        </> : <p className="muted">캔버스에서 요소를 선택하세요.</p>}
      </aside>
    </div>
    <p className="muted workflow-legend">실선은 실행 순서, 점선은 에이전트에 연결된 모델·도구입니다.</p>
  </>;
}

export function WorkflowEditor(props) {
  return <ReactFlowProvider><WorkflowCanvas {...props} /></ReactFlowProvider>;
}
