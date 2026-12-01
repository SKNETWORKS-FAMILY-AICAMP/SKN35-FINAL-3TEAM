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

export function workflowEdge(connection) {
  const { source, target, sourceHandle, targetHandle } = connection;
  return {
    source, target, sourceHandle, targetHandle,
    id: `${source}:${sourceHandle}-${target}:${targetHandle}`,
    type: 'smoothstep',
    className: sourceHandle === 'resource' ? 'workflow-resource-edge' : 'workflow-flow-edge',
    markerEnd: { type: 'arrowclosed' },
  };
}

export function serializeWorkflow(graph) {
  return {
    nodes: graph.nodes.map(({ id, position, data }) => ({
      id, position: { x: position.x, y: position.y },
      data: Object.fromEntries(['kind', 'name', 'variable', 'systemPrompt', 'prompt', 'toolName']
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
  const sourceKind = nodes.find(node => node.id === source)?.data.kind;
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

  if (sourceHandle !== 'out' || targetHandle !== 'in' || sourceKind === 'end' || targetKind === 'start') return false;
  const visited = new Set();
  const pending = [target];
  while (pending.length) {
    const id = pending.pop();
    if (id === source) return false;
    if (visited.has(id)) continue;
    visited.add(id);
    for (const edge of edges) {
      if (edge.source === id && edge.sourceHandle === 'out') pending.push(edge.target);
    }
  }
  return true;
}
