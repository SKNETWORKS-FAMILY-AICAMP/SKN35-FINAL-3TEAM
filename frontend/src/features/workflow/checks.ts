// 게시 전에 고칠 곳: 비어 있거나 이어지지 않은 칸을 화면에서 먼저 찾는다 (캔버스의 빨간 칸, 머리줄 '고칠 곳', 게시 창이 같이 쓴다).
// 서버(agents/workflow/compiler.py)도 게시할 때 다시 검사한다. 여기서 못 찾은 것은 서버가 이유를 알려 준다.
import type { Edge } from '@xyflow/react'
import type { AgentSummary, FieldDef, ToolOption } from '@/api/types'
import { TRIGGER_LABEL, type WorkflowListItem, type WorkflowTriggerRow } from '@/api/workflows'
import type { T } from '@/lib/i18n'
import { branchesOf, kindOf, upstreamOf, type FlowNode } from './nodes'

export type Problem = { nodeId: string; text: string }
type Known = { agents?: AgentSummary[]; tools?: ToolOption[]; workflows?: WorkflowListItem[]; triggers?: WorkflowTriggerRow[] } // 아직 못 불러온 목록은 undefined

const TOKEN = /\{\{\s*([^{}]+?)\s*\}\}/g
const blank = (v: unknown) => v === null || v === undefined || (typeof v === 'string' && !v.trim())
const isTemplate = (v: string) => v.includes('{{')

// 노드 설정 안에서 가리키는 값 경로 전부 ({{…}} 와, 분기·반복이 바로 적는 경로)
export function references(n: FlowNode): string[] {
  const found: string[] = []
  const walk = (v: unknown) => {
    if (typeof v === 'string') for (const m of v.matchAll(TOKEN)) found.push(m[1])
    else if (v && typeof v === 'object') Object.values(v).forEach(walk)
  }
  walk(n.data)
  if (n.type === 'switch') found.push(...n.data.cases.map((c) => c.attr || n.data.attr))
  if (n.type === 'condition') found.push(...n.data.rules.map((r) => r.attr))
  if (n.type === 'loop') found.push(n.data.items)
  return found.filter(Boolean)
}

// 앞에서 만들지 않는 값을 가리키는지. 실행하면 '값을 찾을 수 없습니다'로 멈춘다
function missingValue(path: string, n: FlowNode, before: FlowNode[], inputs: FieldDef[]): boolean {
  const [head, key] = path.split('.')
  if (head === 'item') return n.type !== 'loop'
  if (head === 'input') return !!key && !inputs.some((f) => f.key === key)
  const source = before.find((x) => x.id === head)
  if (!source) return true
  // 에이전트·변수 설정은 적어 둔 이름만 낸다 (실패해도 계속이면 error 도). 나머지는 결과 안쪽 경로라 여기서 알 수 없다
  const names = ['agent', 'transform'].includes(source.type) ? kindOf(source.type).outputs?.(source.data).map((f) => f.key) : undefined
  return !!names && !!key && key !== 'error' && !names.includes(key)
}

// from 에서 이어서 갈 수 있는 칸들 (stop 칸 뒤로는 가지 않는다)
function reach(edges: Edge[], from: string[], stop?: string): Set<string> {
  const reached = new Set<string>()
  const todo = [...from]
  while (todo.length) {
    const id = todo.pop()!
    if (reached.has(id)) continue
    reached.add(id)
    if (id !== stop) todo.push(...edges.filter((e) => e.source === id).map((e) => e.target))
  }
  return reached
}

// '모든 갈래를 기다림' 합치기에 고른 갈래만 오는 길이 있는지 (서버 _check_merge_all 과 같은 규칙)
function mergeWaitsForever(merge: FlowNode, nodes: FlowNode[], edges: Edge[]): boolean {
  const lanes = [...new Set(edges.filter((e) => e.target === merge.id).map((e) => e.source))]
  const splits = nodes.filter((n) => branchesOf(n).length > 1)
  if (splits.some((n) => lanes.includes(n.id))) return true
  return splits.some((n) => {
    const arrivals = new Set(branchesOf(n).flatMap((b) => {
      const targets = edges.filter((e) => e.source === n.id && (e.sourceHandle ?? undefined) === b.id).map((e) => e.target)
      if (n.type === 'approval' && b.id === 'rejected' && !targets.length) return [] // 반려를 잇지 않으면 실행 전체를 멈춘다
      const reached = reach(edges, targets, merge.id)
      return [lanes.map((id) => (reached.has(id) ? '1' : '0')).join('')]
    }))
    return arrivals.size > 1 && [...arrivals].some((a) => a.includes('1') && a.includes('0'))
  })
}

export function findProblems(nodes: FlowNode[], edges: Edge[], inputs: FieldDef[], known: Known, t: T): Problem[] {
  const start = nodes.find((n) => n.type === 'start')
  const reached = reach(edges, start ? [start.id] : [])
  return nodes.filter((n) => n.type !== 'note').flatMap((n) => {
    const out: string[] = []
    const need = (bad: boolean, text: string) => { if (bad) out.push(text) }
    const named = (rows: { key: string }[]) => need(rows.some((r) => blank(r.key)), t('비어 있는 값 이름을 적어 주세요'))
    switch (n.type) {
      case 'start': {
        named(inputs)
        need([inputs.map((f) => f.key), inputs.map((f) => f.description || f.key)].some((names) => new Set(names).size !== names.length), t('받을 값의 이름이 겹쳐요'))
        // 자동으로 돌 때는 물어볼 사람이 없다 → 트리거를 켠 뒤에 만든 값은 트리거에도 정해 둬야 한다
        for (const { kind, configuration: c } of known.triggers?.filter((x) => x.enabled) ?? []) {
          const unset = inputs.filter((f) => !(f.key in (c.inputs ?? {})) && !(f.key in (c.event_inputs ?? {}))).map((f) => f.description || f.key)
          need(unset.length > 0, t('켜 둔 {name} 트리거에 넣을 값을 정하고 저장해 주세요: {list}', { name: t(TRIGGER_LABEL[kind]), list: unset.join(', ') }))
        }
        break
      }
      case 'agent': case 'loop':
        need(!!known.agents && !known.agents.some((a) => a.id === n.data.agent_id), t('지금 쓸 수 없는 에이전트예요. 다른 에이전트를 골라 주세요'))
        need(blank(n.data.task), t('시킬 일을 적어 주세요'))
        if (n.type === 'loop') need(!n.data.items, t('반복할 목록을 골라 주세요'))
        named(n.data.outputs)
        break
      case 'condition':
        need(!n.data.rules.length, t('규칙을 추가해 주세요'))
        need(n.data.rules.some((r) => !r.attr), t('비교할 값을 골라 주세요'))
        need(n.data.rules.some((r) => blank(r.value)), t('비교할 값이 비어 있어요'))
        break
      case 'switch':
        need(n.data.cases.some((c) => !(c.attr || n.data.attr)), t('비교할 값을 골라 주세요'))
        need(n.data.cases.some((c) => blank(c.value)), t('비교할 값이 비어 있어요'))
        break
      case 'merge':
        need(n.data.wait === 'all' && mergeWaitsForever(n, nodes, edges), t("고른 갈래만 오기 때문에 '먼저 끝난 갈래로 바로'로 바꿔 주세요"))
        break
      case 'wait':
        if (n.data.mode === 'until') {
          need(blank(n.data.until), t('언제까지 기다릴지 골라 주세요'))
          need(!blank(n.data.until) && !isTemplate(n.data.until) && Number.isNaN(Date.parse(n.data.until)), t('기다릴 시각을 날짜로 다시 골라 주세요'))
        }
        break
      case 'tool': {
        const tool = known.tools?.find((o) => o.id === n.data.tool_id)
        const filled = (key: string) => n.data.args.some((a) => a.key === key && !blank(a.value))
        need(!n.data.tool_id, t('도구를 골라 주세요'))
        need(!!n.data.tool_id && !!known.tools && !tool, t('지금 쓸 수 없는 도구예요. 다른 도구를 골라 주세요'))
        const empty = (tool?.params ?? []).filter((p) => p.required && !filled(p.name)).map((p) => p.name)
        need(empty.length > 0, t('꼭 채울 값이 비어 있어요: {list}', { list: empty.join(', ') }))
        break
      }
      case 'transform':
        need(!n.data.assignments.length, t('만들 값을 추가해 주세요'))
        named(n.data.assignments)
        break
      case 'subworkflow': {
        const w = known.workflows?.find((x) => x.id === n.data.workflow_id)
        need(!n.data.workflow_id, t('워크플로를 골라 주세요'))
        need(!!n.data.workflow_id && !!known.workflows && !w?.latest_release_no, t('지금 부를 수 없는 워크플로예요. 다른 워크플로를 골라 주세요'))
        const fields = w?.latest_release_no === n.data.release_no ? w.inputs : [] // 옛 버전을 고정했으면 받는 값을 여기서 알 수 없다
        const empty = fields.filter((f) => !n.data.inputs.some((p) => p.key === f.key && !blank(p.value))).map((f) => f.description || f.key)
        need(empty.length > 0, t('넘길 값이 비어 있어요: {list}', { list: empty.join(', ') }))
        break
      }
      case 'notify':
        need(blank(n.data.title), t('제목을 적어 주세요'))
        break
      case 'end':
        named(n.data.outputs)
        need(n.data.outputs.some((o) => blank(o.value)), t('내보낼 값이 비어 있어요'))
        break
    }
    need(!!start && !reached.has(n.id), t('시작 단계에서 이어지지 않았어요'))
    if (reached.has(n.id)) {
      const upstream = upstreamOf(n.id, edges)
      const before = nodes.filter((x) => upstream.has(x.id))
      const lost = [...new Set(references(n).filter((path) => missingValue(path, n, before, inputs)))]
      const steps = lost.filter((p) => !p.startsWith('input.'))
      need(lost.length > steps.length, t('시작 단계에서 뺀 값을 쓰고 있어요. 다른 값으로 바꿔 주세요.'))
      need(steps.length > 0, t('앞 단계에 없는 값을 쓰고 있어요: {list}', { list: steps.join(', ') }))
    }
    return out.map((text) => ({ nodeId: n.id, text }))
  })
}
