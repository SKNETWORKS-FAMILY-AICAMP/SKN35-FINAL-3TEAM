// 답을 기다리는 동안 에이전트 진행 과정을 그리는 그래프 (React Flow v12).
// 프로토타입(skn-final-demo-workspace FlowGraph.jsx)과 같은 방식: 노드는 고정 위치, 서버가 보내는 단계 이벤트로
// 지금 어느 단계에 있는지(지금·승인 대기)와 지나온 길(지나감)을 칠한다.
// 이벤트 모양은 백엔드 harness/progress.py 참고. 툴 인자·질문·답 본문은 오지 않는다.

import React, { useCallback, useEffect, useMemo, useState } from 'react';
import { applyNodeChanges, Background, Handle, Position, ReactFlow, useReactFlow, useStore } from '@xyflow/react';
import '@xyflow/react/dist/style.css';
import { t } from './i18n';

// 단계 종류 → 화면 표시. 위치는 사람이 보기 좋게 고정 (x 는 노드 왼쪽 위, 일반 노드 폭 170 · 끝점 80)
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

// 늘 보이는 길. [출발, 도착, 조건부(점선)]. 이 밖의 길로 가면 그때 선을 더한다 (예: 검색 → 바로 완료)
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

// 두 노드 위치로 선을 붙일 면을 고른다 (같은 줄이면 옆, 위로 가면 오른쪽으로 돌아서)
function sides(source, target) {
  const a = center(source), b = center(target);
  if (Math.abs(a.y - b.y) < 20) return b.x > a.x ? ['r', 'l'] : ['l', 'r'];
  if (b.y < a.y) return Math.abs(a.x - b.x) < 20 ? ['r', 'r'] : ['t', 'b'];
  return ['b', 't'];
}

// React Flow 가 잰 노드 크기(measured)를 계산한 노드에 붙여 둔다. 없으면 선을 그릴 수 없다 (프로토타입 flowNodes.js 와 같음)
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
    <div className="flow-node-label">{t(data.label)}</div>
    {data.sub && <div className="flow-node-sub">{t(data.sub)}</div>}
    {data.detail && <div className="flow-node-detail">{data.detail}</div>}
    {data.visits > 1 && <span className="flow-node-count">×{data.visits}</span>}
  </div>;
}
const nodeTypes = { step: StepNode };
const FIT = { padding: 0.15 };

// 창 크기가 바뀌면(폭 좁힘·사이드바 접기) 그래프를 다시 맞춘다. fitView 속성은 처음 한 번만 맞춘다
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
    // step:N 은 단계 준비(인자 정하기) 표시라 횟수에 넣지 않는다. 실제 실행(tool:...)만 센다
    if ((ACTIVE.has(step.status) || step.kind === 'done') && !step.id.startsWith('step:')) {
      // running 이 같은 id 로 다시 오면(승인 뒤 실행 재개) 한 번으로 센다
      visits[step.kind] = visits[step.kind] ?? new Set();
      visits[step.kind].add(step.id);
    }
  }
  return { path, visits: Object.fromEntries(Object.entries(visits).map(([k, ids]) => [k, ids.size])) };
}

export function summarize(steps) {
  const { path } = walk(steps);
  return path.filter(id => id !== 'start').map(id => t(NODE_INFO[id].label)).join(' → ');
}

export default function AgentFlow({ steps, finished = false }) {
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
      // 검색·작업 노드에는 마지막 툴의 화면 이름, 나머지는 서버가 정한 짧은 설명
      const detail = event && (id === 'search' || id === 'tool' ? [event.label, event.detail].filter(Boolean).join(' · ') : event.detail);
      return {
        id, type: 'step', position: { x: info.x, y: info.y }, draggable: false,
        data: { ...info, state, visits: visits[id] ?? 0, detail: detail || null },
      };
    });

    const pairs = BASE_EDGES.map(([source, target, conditional]) => ({ source, target, conditional }));
    for (const key of walked) {
      const [source, target] = key.split('->');
      if (!pairs.some(p => p.source === source && p.target === target)) pairs.push({ source, target, conditional: true });
    }
    const edges = pairs.map(({ source, target, conditional }) => {
      const id = `${source}->${target}`;
      const isWalked = walked.has(id);
      const [from, to] = sides(source, target);
      return {
        id, source, target, type: 'smoothstep', sourceHandle: from + '-out', targetHandle: to + '-in',
        animated: id === lastStep && current !== null,
        className: isWalked ? 'walked' : conditional ? 'optional' : '',
      };
    });
    return { nodes, edges };
  }, [steps, finished]);

  const [rfNodes, onNodesChange] = useDerivedNodes(nodes);

  return <div className="flow-wrap" role="img" aria-label={t('진행 과정') + ': ' + (summarize(steps) || t('시작'))}>
    <ReactFlow nodes={rfNodes} onNodesChange={onNodesChange} edges={edges} nodeTypes={nodeTypes}
      fitView fitViewOptions={FIT} nodesConnectable={false} elementsSelectable={false}
      zoomOnScroll={false} panOnScroll={false} preventScrolling={false}>
      <Background gap={16} size={1} />
      <FitOnResize />
    </ReactFlow>
    <div className="flow-legend">
      <span><i className="dot active" /> {t('지금')}</span>
      <span><i className="dot waiting" /> {t('승인 대기')}</span>
      <span><i className="dot visited" /> {t('지나감')}</span>
      <span><i className="dot problem" /> {t('막힘·실패')}</span>
      <span><i className="line dashed" /> {t('조건부')}</span>
    </div>
  </div>;
}
