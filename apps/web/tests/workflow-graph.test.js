import assert from 'node:assert/strict';
import test from 'node:test';
import { canConnectWorkflow, initialWorkflow, restoreWorkflow, serializeWorkflow, workflowEdge } from '../src/workflow-graph.js';

const graph = () => {
  const draft = initialWorkflow();
  return { ...draft, nodes: [...draft.nodes,
    ...['agent', 'llm', 'tool', 'llm'].map((kind, index) => ({ id: String(index + 3), data: { kind } })),
  ] };
};
const connect = (source, target, sourceHandle = 'out', targetHandle = 'in') =>
  ({ source, target, sourceHandle, targetHandle });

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
