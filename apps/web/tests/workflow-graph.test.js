import assert from 'node:assert/strict';
import test from 'node:test';
import { agentToolNames, autoLayoutWorkflow, canConnectWorkflow, initialWorkflow, insertSavedAgent, restoreWorkflow, serializeWorkflow,
  teamGraph, updateWorkflowAgent, workflowEdge, workflowFromAgent } from '../src/lib/workflow-graph.js';

const graph = () => {
  const draft = initialWorkflow();
  return { ...draft, nodes: [...draft.nodes,
    ...['agent', 'llm', 'tool', 'llm'].map((kind, index) => ({ id: String(index + 3), data: { kind } })),
  ] };
};
const connect = (source, target, sourceHandle = 'out', targetHandle = 'in') =>
  ({ source, target, sourceHandle, targetHandle });

test('automatic layout separates parallel paths and places shared tools below their agents', () => {
  const draft = graph();
  draft.edges = [connect('1', '3'), connect('1', '4'), connect('3', '2'), connect('4', '2'),
    connect('5', '3', 'resource', 'tool')];
  const arranged = autoLayoutWorkflow(draft);
  const position = id => arranged.nodes.find(node => node.id === id).position;
  assert.ok(position('1').x < position('3').x && position('3').x < position('2').x);
  assert.equal(position('3').x, position('4').x);
  assert.notEqual(position('3').y, position('4').y);
  assert.equal(position('3').x, position('5').x);
  assert.ok(position('5').y > position('4').y);
  assert.equal(arranged.edges, draft.edges);
  assert.deepEqual(autoLayoutWorkflow(arranged), arranged);
});

test('placing a saved agent copies its settings and connects only available tools', () => {
  const source = { name: '요약', description: '문서를 요약합니다', system_prompt: '요약하세요',
    min_grade: 3, tools: ['today', 'disabled_tool'] };
  const graph = insertSavedAgent(initialWorkflow(), source, { x: 200, y: 150 }, [{ name: 'today' }]);
  const imported = serializeWorkflow(graph).nodes.find(node => node.id === '3');
  assert.equal(imported.data.description, source.description);
  assert.equal(imported.data.systemPrompt, source.system_prompt);
  assert.equal(imported.data.minGrade, undefined);  // 에이전트 등급은 없다 (고정 문서에서 계산)
  assert.deepEqual(agentToolNames(graph, '3'), ['today']);
  assert.equal(graph.edges.some(edge => edge.targetHandle === 'in'), false);
  assert.deepEqual(source.tools, ['today', 'disabled_tool']);
});

test('editing a member updates its description and tool connections only', () => {
  const catalog = [{ name: 'today' }, { name: 'remove_me' }, { name: 'search_doc', display_name: '문서 검색' }];
  const draft = workflowFromAgent({ name: '정리', description: '기존 설명', system_prompt: '요약', tools: ['today', 'remove_me'] });
  draft.nodes.push({ id: '8', position: { x: 400, y: 100 }, data: { kind: 'agent', name: '다른 에이전트' } });
  draft.edges.push(connect('4', '8', 'resource', 'tool'));
  const original = serializeWorkflow(draft);
  const updated = updateWorkflowAgent(original, '3', { description: '변경한 설명' }, ['search_doc'], catalog);
  assert.deepEqual(agentToolNames(original, '3'), ['today', 'remove_me']);
  assert.deepEqual(agentToolNames(updated, '3'), ['search_doc']);
  assert.deepEqual(agentToolNames(updated, '8'), ['today']);
  assert.equal(updated.nodes.some(node => node.data.toolName === 'remove_me'), false);
  assert.equal(serializeWorkflow(restoreWorkflow(updated)).nodes.find(node => node.id === '3').data.description, '변경한 설명');
  assert.deepEqual(updated.edges.filter(edge => edge.targetHandle === 'in'), original.edges.filter(edge => edge.targetHandle === 'in'));
});

test('workflow rejects cycles and connections into start or out of end', () => {
  const draft = graph();
  assert.equal(canConnectWorkflow(draft, connect('1', '3')), true);
  assert.equal(canConnectWorkflow(draft, connect('3', '2')), true);
  assert.equal(canConnectWorkflow(draft, connect('3', '1')), false);
  assert.equal(canConnectWorkflow(draft, connect('2', '3')), false);
  draft.edges.push(connect('3', '4'), connect('4', '5'));
  assert.equal(canConnectWorkflow(draft, connect('5', '3')), false);
  assert.equal(canConnectWorkflow(draft, connect('3', '4')), false);
});

test('workflow keeps model and tool connections separate from execution order', () => {
  const draft = graph();
  const model = connect('4', '3', 'resource', 'model');
  const tool = connect('5', '3', 'resource', 'tool');
  assert.equal(canConnectWorkflow(draft, model), true);
  assert.equal(canConnectWorkflow(draft, tool), true);
  assert.equal(canConnectWorkflow(draft, connect('5', '3', 'resource', 'model')), false);
  assert.equal(canConnectWorkflow(draft, connect('3', '4', 'out', 'model')), false);
  draft.edges.push(model, tool);
  assert.equal(canConnectWorkflow(draft, connect('6', '3', 'resource', 'model')), false);
  assert.equal(canConnectWorkflow(draft, connect('3', '4')), true);
});

test('saved graphs restore node configuration and edge type without editor state', () => {
  const draft = initialWorkflow();
  draft.nodes.push({ id: '8', position: { x: 200, y: 190 }, selected: true,
    data: { kind: 'agent', name: '요약', systemPrompt: '세 문장으로 요약하세요.' } });
  draft.nodes.push({ id: '9', position: { x: 400, y: 330 },
    data: { kind: 'tool', name: '오늘 날짜', toolName: 'today' } });
  draft.edges.push(workflowEdge(connect('9', '8', 'resource', 'tool')));

  const stored = serializeWorkflow(draft);
  const restored = restoreWorkflow(JSON.parse(JSON.stringify(stored)));
  assert.equal(stored.nodes[2].selected, undefined);
  assert.equal(restored.nextId, 10);
  assert.equal(restored.edges[0].className, 'workflow-resource-edge');
  assert.deepEqual(serializeWorkflow(restored), stored);
});

test('branch ports accept one edge per outcome and reject cycles across branches', () => {
  const draft = graph();
  draft.nodes.push({ id: '7', data: { kind: 'condition' } }, { id: '8', data: { kind: 'human_approval' } });
  assert.equal(canConnectWorkflow(draft, connect('7', '8', 'out')), false);
  assert.equal(canConnectWorkflow(draft, connect('7', '8', 'true')), true);
  draft.edges.push(connect('7', '8', 'true'));
  assert.equal(canConnectWorkflow(draft, connect('7', '2', 'true')), false);
  assert.equal(canConnectWorkflow(draft, connect('7', '2', 'false')), true);
  assert.equal(canConnectWorkflow(draft, connect('8', '7', 'approved')), false);
  assert.equal(canConnectWorkflow(draft, connect('8', '2', 'rejected')), true);
});

test('team graph splits tools into a worker and a sending executor', () => {
  const catalog = [{ name: 'search_doc', effect: 'read' }, { name: 'fill_document', effect: 'write' },
    { name: 'send_maturity_notice', effect: 'send', display_name: '만기 안내 발송' }];
  const graph = teamGraph({ name: '만기 안내', system_prompt: '만기 고객을 안내합니다',
    tools: ['search_doc', 'fill_document', 'send_maturity_notice'] }, catalog);
  const saved = serializeWorkflow(graph);
  const agents = saved.nodes.filter(node => node.data.kind === 'agent');
  // 검증 역할은 자동으로 넣지 않는다. 작성 도구가 있으면 담당은 작성 역할
  assert.deepEqual(agents.map(node => node.data.role), ['maker', 'executor']);
  const toolsOf = id => saved.edges.filter(edge => edge.target === id && edge.targetHandle === 'tool')
    .map(edge => saved.nodes.find(node => node.id === edge.source).data.toolName);
  assert.deepEqual(agents.map(node => toolsOf(node.id)), [['search_doc', 'fill_document'], ['search_doc', 'send_maturity_notice']]);
  // 실행 흐름: 시작 → 담당 → 실행 → 종료 (한 줄)
  assert.equal(saved.edges.filter(edge => edge.targetHandle === 'in').length, 3);
  // 템플릿 프롬프트는 담당에만 들어간다
  assert.ok(agents[0].data.systemPrompt.startsWith('만기 고객을 안내합니다'));
  assert.ok(!agents[1].data.systemPrompt.includes('만기 고객을 안내합니다'));
  // 실행 역할은 요청과 담당 결과를 받는다
  assert.equal(agents[1].data.prompt, `[요청]\n{{1}}\n\n[작성 결과]\n{{${agents[0].id}}}`);
});

test('team graph worker is a lookup role without write tools, and has no executor without send tools', () => {
  const catalog = [{ name: 'get_review_case', effect: 'read' }, { name: 'submit_review_request', effect: 'send' }];
  const review = teamGraph({ name: '심사', tools: ['get_review_case', 'submit_review_request'] }, catalog);
  assert.deepEqual(review.nodes.filter(node => node.data.kind === 'agent').map(node => node.data.role), ['lookup', 'executor']);
  const graph = teamGraph({ name: '조회', tools: ['search_doc'] }, [{ name: 'search_doc', effect: 'read' }]);
  assert.deepEqual(graph.nodes.filter(node => node.data.kind === 'agent').map(node => node.data.role), ['lookup']);
});
