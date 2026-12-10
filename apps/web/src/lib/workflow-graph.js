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

export function workflowFromAgent(agent, tools = []) {
  const graph = initialWorkflow();
  graph.nodes[1].position.x = 570;
  graph.nodes.push({ id: '3', type: 'workflow', position: { x: 280, y: 120 },
    data: { kind: 'agent', name: agent.name, description: agent.description, systemPrompt: agent.system_prompt } });
  graph.edges = [['1', '3'], ['3', '2']].map(([source, target]) => workflowEdge({
    source, target, sourceHandle: 'out', targetHandle: 'in',
  }));
  agent.tools.forEach((toolName, index) => {
    const id = String(index + 4);
    graph.nodes.push({ id, type: 'workflow', position: { x: 60 + (index % 4) * 175, y: 290 + Math.floor(index / 4) * 90 },
      data: { kind: 'tool', name: tools.find(tool => tool.name === toolName)?.display_name ?? toolName, toolName } });
    graph.edges.push(workflowEdge({ source: id, target: '3', sourceHandle: 'resource', targetHandle: 'tool' }));
  });
  graph.nextId = graph.nodes.length + 1;
  return graph;
}

// 결재선 역할 (서버 harness/workflow_runner.py ROLE_EFFECTS 와 같은 값). 역할마다 쓸 수 있는 도구 효과
export const ROLES = [
  { id: 'lookup', label: '조회', effects: ['read'], hint: '자료를 찾아 정리합니다. 아무것도 바꾸지 않습니다.' },
  { id: 'maker', label: '작성', effects: ['read', 'write'], hint: '문서·초안을 만듭니다. 밖으로 보내지 않습니다.' },
  { id: 'checker', label: '검증', effects: ['read'], hint: '앞 단계 결과를 근거와 대조합니다. "보류"면 바로 앞 담당 에이전트가 고칠 점을 받아 다시 쓰고(최대 2번), 그래도 보류면 뒤의 실행 역할이 보내지 않습니다. (선택)' },
  { id: 'executor', label: '실행', effects: ['read', 'write', 'send'], hint: '메일 발송·심사 제출을 합니다. 상급자 승인을 거칩니다.' },
];
export const roleLabel = role => ROLES.find(item => item.id === role)?.label;

// 발송 도구가 있는 에이전트를 결재선 팀으로 나눈다: 시작 → 담당 → 실행 → 종료.
// 담당은 조회·작성 도구로 일을 하고 템플릿 프롬프트를 받는다 (작성 도구가 있으면 작성 역할, 없으면 조회 역할).
// 실행은 조회·발송 도구를 갖고, 보낼지는 요청과 담당 결과로 정한다. 조회 도구도 주는 것은 담당이 답에 쓰지 않는
// 내부 값(대출 번호 등)을 실행이 직접 다시 찾게 하려는 것이다. 발송은 상급자 승인을 거친다 (config/permissions.yaml approvers).
// 검증 역할은 넣지 않는다: 같은 모델이 같은 자료를 다시 보는 단계라서다. 확인할 기준이 분명하면 편집기에서 직접 넣는다.
export function teamGraph(agent, catalog = []) {
  const effectOf = name => catalog.find(tool => tool.name === name)?.effect ?? 'read';
  const tools = agent.tools ?? [];
  const byEffect = effect => tools.filter(name => effectOf(name) === effect);
  const base = (agent.system_prompt ?? '').trim();
  const writes = byEffect('write').length > 0;
  const sends = byEffect('send').length > 0;
  const steps = [
    { role: writes ? 'maker' : 'lookup', name: writes ? '작성' : '조회', tools: [...byEffect('read'), ...byEffect('write')],
      systemPrompt: [base, sends ? '보내거나 등록할 일이 있으면 무엇을 어디에 보낼지 근거와 함께 정리하세요. 직접 보내지는 않습니다. 발송·등록은 다음 실행 단계가 하므로 "진행할 수 없다"고 결론 내리지 말고, 빠진 서류 같은 주의할 점은 그대로 적으세요.' : '']
        .filter(Boolean).join('\n\n') },
    { role: 'executor', name: '실행', tools: [...byEffect('read'), ...byEffect('send')], skip: !sends,
      systemPrompt: '요청이 발송·등록을 분명히 원할 때만 도구를 실행하세요. 보낼 대상은 앞 단계 결과에 있는 것만 고르고, 도구에 넣을 번호 같은 값이 앞 단계 결과에 없으면 조회 도구로 다시 찾으세요. 빠진 서류 같은 주의할 점은 실행을 막는 이유가 아니니 실행한 뒤 답에 함께 알리세요. 대상이 없거나 다른 담당자 고객처럼 할 수 없는 일일 때만 실행하지 말고 그 이유를 답하세요. 조회만 원하는 요청이면 도구를 쓰지 않고 앞 단계 결과를 그대로 전하세요.' },
  ].filter(step => !step.skip);
  const nodes = [
    { id: '1', type: 'workflow', position: { x: 28, y: 120 }, data: { kind: 'start', name: '시작', variable: 'input' } },
  ];
  const edges = [];
  let previous = '1';
  let next = 2;
  const done = [];  // 앞 역할들의 결과를 다음 역할 입력에 모두 넣는다
  steps.forEach((step, index) => {
    const id = String(next++);
    const prompt = ['[요청]\n{{1}}', ...done.map(([label, ref]) => `[${label} 결과]\n{{${ref}}}`)].join('\n\n');
    nodes.push({ id, type: 'workflow', position: { x: 240 + index * 230, y: 120 },
      data: { kind: 'agent', name: `${agent.name} · ${step.name}`.slice(0, 100), role: step.role,
        systemPrompt: step.systemPrompt, prompt } });
    done.push([step.name, id]);
    edges.push(workflowEdge({ source: previous, target: id, sourceHandle: 'out', targetHandle: 'in' }));
    step.tools.forEach((toolName, toolIndex) => {
      const toolId = String(next++);
      nodes.push({ id: toolId, type: 'workflow', position: { x: 240 + index * 230, y: 290 + toolIndex * 90 },
        data: { kind: 'tool', name: (catalog.find(tool => tool.name === toolName)?.display_name ?? toolName).slice(0, 100), toolName } });
      edges.push(workflowEdge({ source: toolId, target: id, sourceHandle: 'resource', targetHandle: 'tool' }));
    });
    previous = id;
  });
  const end = String(next++);
  nodes.push({ id: end, type: 'workflow', position: { x: 240 + steps.length * 230, y: 120 }, data: { kind: 'end', name: '종료', variable: 'output' } });
  edges.push(workflowEdge({ source: previous, target: end, sourceHandle: 'out', targetHandle: 'in' }));
  return { nodes, edges, nextId: next };
}

export function insertSavedAgent(graph, agent, position, catalog) {
  const id = String(graph.nextId);
  const node = {
    id, type: 'workflow', position, selected: true,
    data: { kind: 'agent', name: agent.name, description: agent.description,
      systemPrompt: agent.system_prompt },  // 에이전트 등급은 없다 (고정 문서에서 계산). 결재선 역할은 패널에서 고른다
  };
  const allowedTools = new Set(catalog.map(tool => tool.name));
  const updated = updateWorkflowAgent({
    ...graph, nodes: [...graph.nodes.map(item => ({ ...item, selected: false })), node],
  }, id, {}, agent.tools.filter(name => allowedTools.has(name)), catalog);
  return restoreWorkflow(updated);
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
      data: Object.fromEntries(['kind', 'name', 'description', 'role', 'variable', 'systemPrompt', 'prompt', 'argumentsTemplate', 'toolName', 'expression', 'operator', 'compareValue', 'case1', 'case2', 'approvalMessage', 'query', 'inputs',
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

const isAgentToolEdge = (edge, agentId) =>
  edge.target === agentId && edge.sourceHandle === 'resource' && edge.targetHandle === 'tool';

export function agentToolNames(graph, agentId) {
  const toolNodes = new Map(graph.nodes.map(node => [node.id, node.data.toolName]));
  return [...new Set(graph.edges.filter(edge => isAgentToolEdge(edge, agentId))
    .map(edge => toolNodes.get(edge.source)).filter(Boolean))];
}

export function updateWorkflowAgent(graph, agentId, fields, selectedTools, catalog) {
  const byId = new Map(graph.nodes.map(node => [node.id, node]));
  const selected = new Set(selectedTools);
  const detached = new Set();
  const edges = graph.edges.filter(edge => {
    if (!isAgentToolEdge(edge, agentId) || selected.has(byId.get(edge.source)?.data.toolName)) return true;
    detached.add(edge.source);
    return false;
  });
  const linked = new Set(edges.flatMap(edge => [edge.source, edge.target]));
  const nodes = graph.nodes.filter(node => !detached.has(node.id) || linked.has(node.id))
    .map(node => node.id === agentId ? { ...node, data: { ...node.data, ...fields } } : node);
  const connected = new Set(agentToolNames({ nodes, edges }, agentId));
  const usedIds = new Set(byId.keys());
  const toolRow = Math.max(0, ...nodes.map(node => node.position.y)) + 105;
  let nextId = 1;
  let added = 0;

  for (const name of selected) {
    if (connected.has(name)) continue;
    let toolNode = nodes.find(node => node.data.kind === 'tool' && node.data.toolName === name);
    if (!toolNode) {
      while (usedIds.has(String(nextId))) nextId++;
      const id = String(nextId);
      const title = catalog.find(tool => tool.name === name)?.display_name ?? name;
      toolNode = { id, position: { x: 60 + (added % 4) * 175, y: Math.min(1_000_000, toolRow + Math.floor(added / 4) * 90) },
        data: { kind: 'tool', name: title.slice(0, 100), toolName: name } };
      usedIds.add(id);
      nodes.push(toolNode);
      added++;
    }
    edges.push({ source: toolNode.id, target: agentId, sourceHandle: 'resource', targetHandle: 'tool' });
  }
  return { ...graph, nodes, edges };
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

export function autoLayoutWorkflow(graph) {
  const outgoing = new Map(graph.nodes.map(node => [node.id, []]));
  const incoming = new Map(graph.nodes.map(node => [node.id, 0]));
  const flowIds = new Set(graph.nodes.filter(node => node.data.kind === 'start').map(node => node.id));
  for (const edge of graph.edges) {
    if (edge.targetHandle !== 'in' || !outgoing.has(edge.source) || !incoming.has(edge.target)) continue;
    outgoing.get(edge.source).push(edge.target);
    incoming.set(edge.target, incoming.get(edge.target) + 1);
    flowIds.add(edge.source);
    flowIds.add(edge.target);
  }

  const depth = new Map();
  const ready = graph.nodes.filter(node => flowIds.has(node.id) && incoming.get(node.id) === 0).map(node => node.id);
  for (let index = 0; index < ready.length; index++) {
    const source = ready[index];
    for (const target of outgoing.get(source)) {
      depth.set(target, Math.max(depth.get(target) ?? 0, (depth.get(source) ?? 0) + 1));
      incoming.set(target, incoming.get(target) - 1);
      if (incoming.get(target) === 0) ready.push(target);
    }
  }

  const positions = new Map();
  const columnBottoms = new Map();
  const columnWidth = Math.max(200, ...graph.nodes.map(node => node.measured?.width ?? 0)) + 100;
  const verticalGap = 46;
  const height = node => node.measured?.height ?? 138;
  function place(node, column, top) {
    positions.set(node.id, { x: 32 + column * columnWidth, y: top });
    columnBottoms.set(column, top + height(node) + verticalGap);
  }

  for (const node of graph.nodes) {
    if (!flowIds.has(node.id)) continue;
    const column = depth.get(node.id) ?? 0;
    place(node, column, columnBottoms.get(column) ?? 42);
  }

  const flowBottom = Math.max(42, ...columnBottoms.values());
  const resources = new Map();
  for (const edge of graph.edges) {
    if (edge.sourceHandle === 'resource' && !resources.has(edge.source) && flowIds.has(edge.target)) {
      resources.set(edge.source, depth.get(edge.target) ?? 0);
    }
  }
  for (const node of graph.nodes) {
    if (positions.has(node.id) || !resources.has(node.id)) continue;
    const column = resources.get(node.id);
    place(node, column, Math.max(flowBottom, columnBottoms.get(column) ?? 0));
  }

  const unconnectedTop = Math.max(flowBottom, ...columnBottoms.values());
  const unconnectedColumns = Math.max(1, ...Array.from(depth.values(), value => value + 1));
  let unconnected = 0;
  for (const node of graph.nodes) {
    if (positions.has(node.id)) continue;
    const column = unconnected++ % unconnectedColumns;
    place(node, column, Math.max(unconnectedTop, columnBottoms.get(column) ?? 0));
  }
  return { ...graph, nodes: graph.nodes.map(node => ({ ...node, position: positions.get(node.id) })) };
}
