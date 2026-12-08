// 답을 기다리는 동안 에이전트 진행 과정을 그리는 그래프 (React Flow v12).
// 노드는 고정 위치, 서버가 보내는 단계 이벤트(harness/progress.py)로 지금 단계·지나온 길을 칠한다. 툴 인자·질문·답 본문은 오지 않는다.
import React, { useCallback, useEffect, useMemo, useState } from 'react';
import { applyNodeChanges, Background, Handle, Position, ReactFlow, useReactFlow, useStore } from '@xyflow/react';
import '@xyflow/react/dist/style.css';

const NODE_INFO = {
  start: { label: '시작', x: 260, y: 0, kind: 'terminal' },
  plan: { label: '계획', sub: '어떤 도구를 어떤 순서로', x: 215, y: 70 },
  search: { label: '조회·검색', sub: '규정·시장·대출 데이터', x: 0, y: 165 },
  tool: { label: '작업 실행', sub: '등록·발송', x: 435, y: 165 },
  approval: { label: '사람 승인', sub: '승인해야 실행', x: 435, y: 260, kind: 'human' },
  answer: { label: '답 작성', x: 215, y: 260 },
  check: { label: '답 검증', sub: '근거·숫자 대조', x: 215, y: 345 },
  done: { label: '완료', x: 260, y: 430, kind: 'terminal' },
};
const WIDTH = { terminal: 80 };
const BASE_EDGES = [
  ['start', 'plan'], ['plan', 'search'], ['plan', 'tool', true], ['search', 'tool', true],
  ['tool', 'approval', true], ['search', 'answer'], ['tool', 'answer'],
  ['answer', 'check'], ['check', 'answer', true], ['check', 'done'],
];
const ACTIVE = new Set(['running', 'waiting']);
const PROBLEM = new Set(['denied', 'error']);

function center(id) {
  const info = NODE_INFO[id];
  return { x: info.x + (WIDTH[info.kind] ?? 170) / 2, y: info.y };
}

function sides(source, target) {
  const a = center(source), b = center(target);
  if (Math.abs(a.y - b.y) < 20) return b.x > a.x ? ['r', 'l'] : ['l', 'r'];
  if (b.y < a.y) return Math.abs(a.x - b.x) < 20 ? ['r', 'r'] : ['t', 'b'];
  return ['b', 't'];
}

// React Flow 가 잰 노드 크기(measured)를 이어 붙인다. 없으면 선을 그릴 수 없다
function useDerivedNodes(computed) {
  const [nodes, setNodes] = useState(computed);
  useEffect(() => {
    setNodes(previous => computed.map(node => {
      const old = previous.find(p => p.id === node.id);
      return old?.measured ? { ...node, measured: old.measured } : node;
    }));
  }, [computed]);
  const onNodesChange = useCallback(changes => setNodes(current => applyNodeChanges(changes, current)), []);
  return [nodes, onNodesChange];
}

const HANDLES = [['t', Position.Top], ['b', Position.Bottom], ['l', Position.Left], ['r', Position.Right]];

function StepNode({ data }) {
  return <div className={`flow-node ${data.kind ?? ''} ${data.state}`} title={data.detail || undefined}>
    {HANDLES.map(([id, position]) => <React.Fragment key={id}>
      <Handle type="target" id={id + '-in'} position={position} isConnectable={false} />
      <Handle type="source" id={id + '-out'} position={position} isConnectable={false} />
    </React.Fragment>)}
    <div className="flow-node-label">{data.label}</div>
    {data.sub && <div className="flow-node-sub">{data.sub}</div>}
    {data.detail && <div className="flow-node-detail">{data.detail}</div>}
    {data.visits > 1 && <span className="flow-node-count">×{data.visits}</span>}
  </div>;
}
const nodeTypes = { step: StepNode };
const FIT = { padding: 0.15 };

function FitOnResize() {
  const { fitView } = useReactFlow();
  const width = useStore(state => state.width);
  const height = useStore(state => state.height);
  useEffect(() => { fitView(FIT); }, [width, height, fitView]);
  return null;
}

// 이벤트 → 지나간 단계 순서. 같은 단계가 이어지면 하나로 본다 (검색 두 번 → ×2)
export function walk(steps) {
  const path = ['start'];
  const visits = {};
  for (const step of steps) {
    if (!NODE_INFO[step.kind]) continue;
    if (path[path.length - 1] !== step.kind) path.push(step.kind);
    if ((ACTIVE.has(step.status) || step.kind === 'done') && !step.id.startsWith('step:')) {
      visits[step.kind] = visits[step.kind] ?? new Set();
      visits[step.kind].add(step.id);
    }
  }
  return { path, visits: Object.fromEntries(Object.entries(visits).map(([k, ids]) => [k, ids.size])) };
}

// 한 줄 요약: 처음 지나간 순서대로 한 번씩만 (검증 중 원문 재확인 같은 되돌아감은 그래프에서만 보인다)
export function summarizeFlow(steps) {
  const { path } = walk(steps);
  const seen = [...new Set(path.filter(id => id !== 'start' && id !== 'done'))];
  if (path.includes('done')) seen.push('done');
  return seen.map(id => NODE_INFO[id].label).join(' → ');
}

export default function AgentFlow({ steps, finished = false, theme }) {
  const { nodes, edges } = useMemo(() => {
    const { path, visits } = walk(steps);
    const last = {};
    for (const step of steps) last[step.kind] = step;
    const current = finished ? null : path[path.length - 1];
    const walked = new Set(path.slice(1).map((id, i) => `${path[i]}->${id}`));
    const lastStep = path.length > 1 ? `${path[path.length - 2]}->${path[path.length - 1]}` : null;

    const nodes = Object.entries(NODE_INFO).map(([id, info]) => {
      const event = last[id];
      let state = id === 'start' || visits[id] ? 'visited' : 'idle';
      if (event && PROBLEM.has(event.status)) state = 'problem';
      if (id === current && event) state = event.status === 'waiting' ? 'waiting' : PROBLEM.has(event.status) ? 'problem' : 'active';
      const detail = event && (id === 'search' || id === 'tool' ? [event.label, event.detail].filter(Boolean).join(' · ') : event.detail);
      return { id, type: 'step', position: { x: info.x, y: info.y }, draggable: false,
        data: { ...info, state, visits: visits[id] ?? 0, detail: detail || null } };
    });

    const pairs = BASE_EDGES.map(([source, target, conditional]) => ({ source, target, conditional }));
    for (const key of walked) {
      const [source, target] = key.split('->');
      if (!pairs.some(p => p.source === source && p.target === target)) pairs.push({ source, target, conditional: true });
    }
    const edges = pairs.map(({ source, target, conditional }) => {
      const id = `${source}->${target}`;
      const [from, to] = sides(source, target);
      return { id, source, target, type: 'smoothstep', sourceHandle: from + '-out', targetHandle: to + '-in',
        animated: id === lastStep && current !== null,
        className: walked.has(id) ? 'walked' : conditional ? 'optional' : '' };
    });
    return { nodes, edges };
  }, [steps, finished]);

  const [rfNodes, onNodesChange] = useDerivedNodes(nodes);

  return <div className="flow-wrap" role="img" aria-label={'진행 과정: ' + (summarizeFlow(steps) || '시작')}>
    <ReactFlow nodes={rfNodes} onNodesChange={onNodesChange} edges={edges} nodeTypes={nodeTypes} colorMode={theme}
      fitView fitViewOptions={FIT} nodesConnectable={false} elementsSelectable={false}
      zoomOnScroll={false} panOnScroll={false} preventScrolling={false}>
      <Background gap={16} size={1} />
      <FitOnResize />
    </ReactFlow>
    <div className="flow-legend">
      <span><i className="dot active" /> 지금</span>
      <span><i className="dot waiting" /> 승인 대기</span>
      <span><i className="dot visited" /> 지나감</span>
      <span><i className="dot problem" /> 막힘·실패</span>
      <span><i className="line dashed" /> 조건부</span>
    </div>
  </div>;
}
