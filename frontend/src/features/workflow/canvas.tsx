// 캔버스의 모양(선·배경·조작 줄)과, 지난 실행을 그때 그래프 위에 보여 주는 읽기 전용 캔버스.
import { Background, BackgroundVariant, Controls, MarkerType, ReactFlow, ReactFlowProvider, useNodesState, type Edge } from '@xyflow/react'
import '@xyflow/react/dist/style.css'
import { History } from 'lucide-react'
import { useState, type ReactNode } from 'react'
import type { WorkflowGraph } from '@/api/types'
import { useT, type T } from '@/lib/i18n'
import { useWorkflowNames } from './names'
import { branchesOf, inputNames, joinsOf, nodeTypes, START_ID, toFlow, type FlowNode, type RunStatus } from './nodes'

export const FIT_VIEW = { padding: '8%' as const, maxZoom: 1 } // 숫자로 적으면 비율이 아니라 픽셀이다. 화면 맞춤은 100% 보다 크게 키우지 않는다 (노드가 한두 개일 때 거대하게 보이지 않게)
export const MIN_ZOOM = 0.2 // 노드가 많은 워크플로도 한 화면에 다 보이게 (React Flow 기본은 0.5)

// 선: 굵게·화살표로 방향이 보이게. 고른 선과 실행 중인 단계로 가는 선은 강조색
export const EDGE_COLOR = { idle: 'var(--muted-foreground)', on: 'var(--primary)' }
const edgeLook = (on: boolean) => ({
  type: 'smoothstep' as const,
  style: { strokeWidth: on ? 2.5 : 2, stroke: on ? EDGE_COLOR.on : EDGE_COLOR.idle },
  markerEnd: { type: MarkerType.ArrowClosed, width: 16, height: 16, color: on ? EDGE_COLOR.on : EDGE_COLOR.idle },
})

// 갈래가 여럿인 단계에서 나가는 선에는 갈래 이름(IF·ELSE·그 외 …)을 붙인다
export function dressEdges(edges: Edge[], nodes: FlowNode[], status: Record<string, RunStatus>, t: T): Edge[] {
  return edges.map((e) => {
    const source = nodes.find((n) => n.id === e.source)
    const exits = source ? branchesOf(source, t) : []
    const running = status[e.target] === 'running'
    return {
      ...e, ...edgeLook(!!e.selected || running), animated: running,
      label: exits.length > 1 ? exits.find((b) => b.id === e.sourceHandle)?.label : undefined,
      labelStyle: { fontSize: 11, fontWeight: 600, fill: 'var(--foreground)' },
      labelBgStyle: { fill: 'var(--card)', stroke: 'var(--border)' }, labelBgPadding: [6, 3] as [number, number], labelBgBorderRadius: 6,
    }
  })
}

export const CanvasDecor = () => (
  <>
    <Background variant={BackgroundVariant.Dots} gap={16} size={1.2} />
    {/* 시안: 아래 가운데 떠 있는 둥근 조작 줄 */}
    <Controls position="bottom-center" orientation="horizontal" showInteractive={false} className="overflow-hidden rounded-xl! border! shadow-md!" />
  </>
)

// 칸의 크기는 React Flow 가 재서 nodes 에 되돌려 준다. 상태가 바뀔 때마다 칸을 새로 만들면 잰 크기를 잃어 칸이 사라지므로, 칸은 처음 한 번만 만들고 표시할 값만 얹는다
function RunFlow({ graph, status }: { graph: WorkflowGraph; status: Record<string, RunStatus> }) {
  const t = useT()
  const { captionOf } = useWorkflowNames()
  const [start] = useState(() => toFlow(graph))
  const [nodes, , onNodesChange] = useNodesState(start.nodes)
  const joins = joinsOf(start.edges, nodes.find((n) => n.type === 'start')?.id ?? START_ID)
  const shown = nodes.map((n) => ({ ...n, data: { ...n.data, caption: captionOf(n), names: inputNames(graph.inputs), status: status[n.id], first: joins.has(n.id) && n.data.wait === 'any' } }) as FlowNode)
  return (
    <ReactFlow nodes={shown} edges={dressEdges(start.edges, shown, status, t)} onNodesChange={onNodesChange} nodeTypes={nodeTypes} nodesDraggable={false} nodesConnectable={false} elementsSelectable={false}
      fitView fitViewOptions={FIT_VIEW} minZoom={MIN_ZOOM} proOptions={{ hideAttribution: true }} style={{ background: 'transparent' }}>
      <CanvasDecor />
    </ReactFlow>
  )
}

// 다른 실행으로 바꿀 때는 key 로 새로 그린다
export function PastRunCanvas({ graph, status, title, action }: { graph?: WorkflowGraph; status: Record<string, RunStatus>; title: string; action?: ReactNode }) {
  return (
    <div className="flex min-h-0 flex-1 flex-col bg-background">
      <div className="flex min-h-11 flex-wrap items-center gap-2 border-b bg-accent px-4 py-1.5 text-sm text-accent-foreground">
        <History aria-hidden className="size-4" /><span className="flex-1">{title}</span>{action}
      </div>
      <div className="min-h-0 flex-1">{graph && <ReactFlowProvider><RunFlow graph={graph} status={status} /></ReactFlowProvider>}</div>
    </div>
  )
}
