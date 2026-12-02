export function initialWorkflow() {
  return {
    nodes: [
      { id: '1', type: 'workflow', position: { x: 28, y: 120 }, data: { kind: 'start', name: '시작', variable: 'input' } },
      { id: '2', type: 'workflow', position: { x: 490, y: 120 }, data: { kind: 'end', name: '종료', variable: 'output' } },
    ],
    edges: [],
    nextId: 3,
  };
}

export const branchOutputs = {
  condition: [['true', 'True'], ['false', 'False']],
  router: [['case_1', '경로 1'], ['case_2', '경로 2'], ['default', '기본']],
  human_approval: [['approved', '승인'], ['rejected', '반려']],
};

// 실패 처리를 둘 수 있는 노드. onError 가 branch 면 "실패" 출력이 생긴다 (서버 harness/workflow_runner.py 와 같은 규칙)
export const recoverableKinds = new Set(['llm', 'rag_search', 'tool', 'agent']);
export const ERROR_LABEL = '실패';

export function workflowEdge(connection) {
  const { source, target, sourceHandle, targetHandle } = connection;
  return {
    source, target, sourceHandle, targetHandle,
    id: `${source}:${sourceHandle}-${target}:${targetHandle}`,
    type: 'smoothstep',
    label: sourceHandle === 'error' ? ERROR_LABEL : Object.values(branchOutputs).flat().find(([id]) => id === sourceHandle)?.[1],
    className: sourceHandle === 'resource' ? 'workflow-resource-edge'
      : sourceHandle === 'error' ? 'workflow-flow-edge workflow-error-edge' : 'workflow-flow-edge',
    markerEnd: { type: 'arrowclosed' },
  };
}

export function serializeWorkflow(graph) {
  return {
    nodes: graph.nodes.map(({ id, position, data }) => ({
      id, position: { x: position.x, y: position.y },
      data: Object.fromEntries(['kind', 'name', 'variable', 'systemPrompt', 'prompt', 'toolName', 'expression', 'operator', 'compareValue', 'case1', 'case2', 'approvalMessage', 'query', 'inputs',
        'retries', 'timeoutSec', 'onError', 'fallback']
        .filter(key => data[key] != null).map(key => [key, data[key]])),
    })),
    edges: graph.edges.map(({ source, target, sourceHandle, targetHandle }) => ({ source, target, sourceHandle, targetHandle })),
  };
}

export function restoreWorkflow(graph) {
  const nodes = graph.nodes.map(node => ({ ...node, type: 'workflow' }));
  return { nodes, edges: graph.edges.map(workflowEdge), nextId: 1 + Math.max(0, ...nodes.map(node => Number(node.id))) };
}

export function canConnectWorkflow({ nodes, edges }, connection) {
  const { source, target, sourceHandle, targetHandle } = connection;
  if (!source || !target || source === target) return false;
  const sourceNode = nodes.find(node => node.id === source);
  const sourceKind = sourceNode?.data.kind;
  const targetKind = nodes.find(node => node.id === target)?.data.kind;
  if (!sourceKind || !targetKind) return false;
  if (edges.some(edge => edge.source === source && edge.target === target
    && edge.sourceHandle === sourceHandle && edge.targetHandle === targetHandle)) return false;

  if (sourceHandle === 'resource') {
    if (targetKind !== 'agent') return false;
    if (sourceKind === 'tool') return targetHandle === 'tool';
    return sourceKind === 'llm' && targetHandle === 'model'
      && !edges.some(edge => edge.target === target && edge.targetHandle === 'model');
  }

  if (sourceHandle === 'error') {
    if (sourceNode.data.onError !== 'branch' || targetHandle !== 'in' || targetKind === 'start') return false;
    if (edges.some(edge => edge.source === source && edge.sourceHandle === 'error')) return false;
    return !reaches(edges, target, source);
  }
  const outputs = branchOutputs[sourceKind];
  if (targetHandle !== 'in' || sourceKind === 'end' || targetKind === 'start') return false;
  if (outputs ? !outputs.some(([id]) => id === sourceHandle) : sourceHandle !== 'out') return false;
  if (outputs && edges.some(edge => edge.source === source && edge.sourceHandle === sourceHandle)) return false;
  return !reaches(edges, target, source);
}

// from 에서 실행 흐름을 따라 to 에 닿는가 (닿으면 연결하면 순환이 생긴다)
function reaches(edges, from, to) {
  const visited = new Set();
  const pending = [from];
  while (pending.length) {
    const id = pending.pop();
    if (id === to) return true;
    if (visited.has(id)) continue;
    visited.add(id);
    for (const edge of edges) {
      if (edge.source === id && edge.sourceHandle !== 'resource') pending.push(edge.target);
    }
  }
  return false;
}

// 시작 노드 입력 항목. 노드 프롬프트에서 {{input.name}} 으로 쓴다 (서버 routers/workflows.py InputField 와 같은 모양)
export const inputTypes = [['text', '한 줄 글'], ['paragraph', '여러 줄 글'], ['number', '숫자'], ['date', '날짜'], ['select', '선택']];
export const INPUT_NAME = /^[A-Za-z_][A-Za-z0-9_]{0,39}$/;

export function startInputs(graph) {
  return graph.nodes.find(node => node.data.kind === 'start')?.data.inputs ?? [];
}
