// 템플릿 카드 위 그림: 이 템플릿이 만들어 주는 결과물을 작게 그린 장면 (그래프·메일·달력·영수증·체크리스트·문서).
// 템플릿마다 그림을 정해 두지 않는다 — 저장할 때 모델이 고른 아이콘(spec.icon)으로, 없으면 든 도구·서브에이전트의 분류로 장면을 고른다.
// 그래서 관리자가 새 템플릿을 만들어도 알맞은 장면이 붙는다. 강조색은 바탕색과 같은 색(currentColor), 종이·선은 테마 색이라 어두운 모드에서도 맞는다.
import type { ReactNode } from 'react'
import type { AgentTemplate, Catalog } from '@/api/types'
import { cn } from '@/lib/utils'
import { tintOf } from './template'

type Scene = 'chart' | 'mail' | 'calendar' | 'receipt' | 'checklist' | 'document'

// 아이콘 묶음 키(template-icon.tsx TEMPLATE_ICONS) → 장면. 여기 없는 키는 문서 장면
const ICON_SCENE: Record<string, Scene> = {
  'trending-up': 'chart', 'chart-line': 'chart', 'chart-column': 'chart', 'chart-pie': 'chart', presentation: 'chart',
  newspaper: 'chart', globe: 'chart', coins: 'chart', 'piggy-bank': 'chart',
  mail: 'mail', send: 'mail', inbox: 'mail', 'message-square': 'mail', headset: 'mail', phone: 'mail',
  'calendar-days': 'calendar', clock: 'calendar', 'alarm-clock': 'calendar', bell: 'calendar',
  calculator: 'receipt', receipt: 'receipt', wallet: 'receipt', 'credit-card': 'receipt', banknote: 'receipt', table: 'receipt', sheet: 'receipt',
  'clipboard-check': 'checklist', 'clipboard-list': 'checklist', 'shield-check': 'checklist', scale: 'checklist',
  'user-check': 'checklist', target: 'checklist', landmark: 'checklist', handshake: 'checklist',
}
// 도구 분류(백엔드 ToolSpec.domain) → 장면. 앞에 있을수록 먼저 (결과물이 더 뚜렷한 분류부터)
const CATEGORY_SCENE: [string, Scene][] = [
  ['시장', 'chart'], ['예약', 'calendar'], ['메일', 'mail'], ['계산', 'receipt'], ['여신', 'checklist'], ['심사', 'checklist'], ['문서', 'document'],
]

function sceneOf(template: AgentTemplate, catalog?: Catalog): Scene {
  const picked = template.spec.icon && ICON_SCENE[template.spec.icon]
  if (picked) return picked
  const tools = new Map((catalog?.tools ?? []).map((tool) => [tool.id, tool]))
  const subTools = (catalog?.subagents ?? []).filter((sub) => template.spec.subagents.includes(sub.id)).flatMap((sub) => sub.tools)
  const categories = new Set([...template.spec.tools, ...subTools].map((id) => tools.get(id)?.category).filter(Boolean))
  return CATEGORY_SCENE.find(([category]) => categories.has(category))?.[1] ?? 'document'
}

export function TemplateArt({ template, catalog }: { template: AgentTemplate; catalog?: Catalog }) {
  const Draw = SCENES[sceneOf(template, catalog)]
  return (
    <div aria-hidden className={cn('flex h-[112px] items-center justify-center overflow-hidden', tintOf(template.id), !template.ready && 'grayscale')}>
      <svg viewBox="0 0 240 108" className="h-full w-auto">
        <Draw />
      </svg>
    </div>
  )
}

// ── 그리기 조각 ──
const LINE = 'fill-foreground/10' // 회색 글줄
const FAINT = 'fill-foreground/[0.06]'
const SOFT = { fill: 'currentColor', opacity: 0.16 } // 옅은 강조
const ACCENT = { fill: 'currentColor' }

// 그림자 깔린 종이
function Paper({ x, y, w, h, r = 8 }: { x: number; y: number; w: number; h: number; r?: number }) {
  return (
    <>
      <rect x={x} y={y + 3} width={w} height={h} rx={r} className="fill-foreground/[0.06]" />
      <rect x={x} y={y} width={w} height={h} rx={r} className="fill-card stroke-border" strokeWidth={1} />
    </>
  )
}
const Bar = ({ x, y, w, h = 4, className = LINE, ...rest }: { x: number; y: number; w: number; h?: number; className?: string; fill?: string; opacity?: number }) =>
  <rect x={x} y={y} width={w} height={h} rx={h / 2} className={className} {...rest} />
const Check = ({ x, y }: { x: number; y: number }) =>
  <path d={`M${x - 2.5} ${y} l2 2 l3.5 -4`} fill="none" stroke="#fff" strokeWidth={1.6} strokeLinecap="round" strokeLinejoin="round" />

// 그래프: 막대 위 꺾은선 + 오른쪽에 요약 숫자 카드
function ChartScene() {
  const pts = [[66, 72], [84, 63], [102, 67], [120, 52], [138, 56], [156, 42], [174, 34]]
  const heights = [20, 28, 24, 36, 32, 42, 48]
  return (
    <>
      <Paper x={42} y={12} w={152} h={84} />
      <Bar x={54} y={22} w={36} h={5} className="fill-foreground/20" />
      {[44, 60, 76].map((y) => <line key={y} x1={54} x2={182} y1={y} y2={y} className="stroke-foreground/10" strokeDasharray="2 3" />)}
      {heights.map((h, i) => <rect key={i} x={61 + i * 18} y={86 - h} width={10} height={h} rx={2} className={FAINT} />)}
      <polygon points={`66,86 ${pts.map((p) => p.join(',')).join(' ')} 174,86`} {...ACCENT} opacity={0.1} />
      <polyline points={pts.map((p) => p.join(',')).join(' ')} fill="none" stroke="currentColor" strokeWidth={2} strokeLinecap="round" strokeLinejoin="round" />
      {pts.map(([x, y]) => <circle key={x} cx={x} cy={y} r={2.5} className="fill-card" stroke="currentColor" strokeWidth={1.5} />)}
      <Paper x={170} y={54} w={54} h={34} />
      <Bar x={178} y={62} w={24} />
      <Bar x={178} y={71} w={30} h={8} {...ACCENT} className="" />
      <path d="M214 78 l3 -5 l3 5 z" {...ACCENT} />
    </>
  )
}

// 메일: 받은 편지 목록(하나 강조) + 위에 겹친 회신 초안
function MailScene() {
  return (
    <>
      <Paper x={28} y={12} w={112} h={84} />
      {[22, 46, 70].map((y, i) => (
        <g key={y}>
          {i === 1 && <rect x={34} y={y - 4} width={100} height={22} rx={6} {...SOFT} />}
          <circle cx={46} cy={y + 7} r={6} {...(i === 1 ? ACCENT : {})} className={i === 1 ? undefined : LINE} />
          <Bar x={58} y={y + 1} w={i === 1 ? 50 : 60} />
          <Bar x={58} y={y + 9} w={40} className={FAINT} />
        </g>
      ))}
      <Paper x={116} y={30} w={98} h={66} />
      <Bar x={126} y={40} w={34} h={5} {...ACCENT} className="" opacity={0.75} />
      <Bar x={126} y={52} w={76} />
      <Bar x={126} y={60} w={66} />
      <Bar x={126} y={68} w={48} />
      <rect x={168} y={80} width={38} height={11} rx={5.5} {...ACCENT} />
      <path d="M182 82.5 l9 3 l-9 3 l1.8 -3 z" fill="#fff" />
    </>
  )
}

// 달력: 날짜 몇 개 표시 + 알림 종 + 'D-n' 꼬리표
function CalendarScene() {
  const marked: Record<string, 'on' | 'soft' | 'ring'> = { '1-4': 'on', '2-2': 'soft', '3-5': 'ring' }
  return (
    <>
      <Paper x={58} y={12} w={114} h={86} />
      <path d="M66 12 h98 a8 8 0 0 1 8 8 v10 h-114 v-10 a8 8 0 0 1 8 -8 z" {...ACCENT} />
      {[84, 146].map((x) => <rect key={x} x={x} y={7} width={4} height={10} rx={2} className="fill-foreground/25" />)}
      {Array.from({ length: 28 }, (_, k) => {
        const r = Math.floor(k / 7), c = k % 7, x = 67 + c * 14.5, y = 37 + r * 14.5
        const m = marked[`${r}-${c}`]
        if (m === 'ring') return <rect key={k} x={x - 1} y={y - 1} width={13} height={12} rx={3} fill="none" stroke="currentColor" strokeWidth={1.5} />
        return <rect key={k} x={x} y={y} width={11} height={10} rx={2} className={m ? undefined : FAINT} {...(m === 'on' ? ACCENT : m === 'soft' ? SOFT : {})} />
      })}
      <circle cx={176} cy={22} r={14} {...ACCENT} />
      <circle cx={176} cy={22} r={14} fill="none" className="stroke-card" strokeWidth={2} />
      <path d="M176 14.5 c-4 0 -6 3 -6 6.5 v3.5 l-2 3 h16 l-2 -3 v-3.5 c0 -3.5 -2 -6.5 -6 -6.5 z" fill="#fff" />
      <circle cx={176} cy={29.5} r={1.8} fill="#fff" />
      <Paper x={22} y={58} w={54} h={28} />
      <rect x={30} y={65} width={14} height={14} rx={4} {...SOFT} />
      <Bar x={33} y={70} w={8} h={4} {...ACCENT} className="" />
      <Bar x={50} y={66} w={18} />
      <Bar x={50} y={74} w={13} className={FAINT} />
    </>
  )
}

// 영수증: 항목·금액(하나 강조) + 합계, 옆에 한도 비교 막대
function ReceiptScene() {
  const teeth = Array.from({ length: 10 }, () => 'l-4 4 l-4 -4').join(' ')
  const d = `M76 10 H140 A8 8 0 0 1 148 18 V92 ${teeth} V18 A8 8 0 0 1 76 10 Z` // 아래가 톱니인 종이 (148 → 68)
  return (
    <>
      <path d={d} transform="translate(0 3)" className="fill-foreground/[0.06]" />
      <path d={d} className="fill-card stroke-border" strokeWidth={1} />
      <Bar x={80} y={20} w={30} h={5} className="fill-foreground/20" />
      {[34, 44, 54, 64].map((y) => (
        <g key={y}>
          <Bar x={80} y={y} w={34} />
          <Bar x={122} y={y} w={18} {...(y === 54 ? ACCENT : {})} className={y === 54 ? '' : LINE} />
        </g>
      ))}
      <line x1={80} x2={140} y1={75} y2={75} className="stroke-foreground/15" strokeDasharray="3 3" />
      <Bar x={80} y={81} w={22} h={5} className="fill-foreground/20" />
      <Bar x={116} y={80} w={24} h={8} {...ACCENT} className="" />
      <Paper x={150} y={38} w={72} h={42} />
      <Bar x={158} y={46} w={28} />
      <Bar x={158} y={56} w={42} h={6} />
      <Bar x={158} y={67} w={56} h={6} {...ACCENT} className="" />
      <line x1={204} x2={204} y1={52} y2={77} className="stroke-foreground/40" strokeDasharray="2 2" />
      <circle cx={68} cy={74} r={11} className="fill-card stroke-border" />
      <path d="M63.5 74 l3 3 l5.5 -6" fill="none" stroke="currentColor" strokeWidth={2} strokeLinecap="round" strokeLinejoin="round" />
    </>
  )
}

// 체크리스트: 클립보드에 확인한 줄·빠진 줄 + 옆에 '확인 필요' 꼬리표
function ChecklistScene() {
  const rows: ['done' | 'miss', number][] = [['done', 56], ['done', 44], ['miss', 50], ['done', 38]]
  return (
    <>
      <Paper x={66} y={16} w={106} h={84} />
      <rect x={99} y={9} width={40} height={13} rx={4} {...ACCENT} />
      {rows.map(([state, w], i) => {
        const y = 32 + i * 16
        return (
          <g key={y}>
            {state === 'done'
              ? <><rect x={78} y={y} width={11} height={11} rx={3} {...ACCENT} /><Check x={83.5} y={y + 5.5} /></>
              : <rect x={78.5} y={y + 0.5} width={10} height={10} rx={3} fill="none" stroke="currentColor" strokeWidth={1.2} strokeDasharray="2 2" />}
            <Bar x={96} y={y + 3.5} w={w} className={state === 'miss' ? '' : LINE} {...(state === 'miss' ? SOFT : {})} />
          </g>
        )
      })}
      <Paper x={156} y={56} w={64} h={30} />
      <circle cx={170} cy={71} r={7} {...ACCENT} />
      <Bar x={169} y={66.5} w={2} h={5.5} className="fill-white" />
      <circle cx={170} cy={75} r={1.1} fill="#fff" />
      <Bar x={182} y={65} w={30} />
      <Bar x={182} y={73} w={22} className={FAINT} />
    </>
  )
}

// 문서: 글 가운데 근거 줄 강조 + 옆에 답 말풍선(근거 꼬리표)
function DocumentScene() {
  const widths = [72, 64, 70, 58, 68, 50]
  return (
    <>
      <Paper x={34} y={10} w={100} h={88} />
      <Bar x={46} y={20} w={40} h={5} className="fill-foreground/20" />
      <rect x={42} y={45} width={86} height={20} rx={4} {...SOFT} />
      {widths.map((w, i) => {
        const y = 34 + i * 9.5
        const hit = i === 1 || i === 2
        return <Bar key={y} x={46} y={y} w={w} {...(hit ? ACCENT : {})} className={hit ? '' : LINE} opacity={hit ? 0.7 : undefined} />
      })}
      <path d="M126 28 h84 a10 10 0 0 1 10 10 v30 a10 10 0 0 1 -10 10 h-62 l-10 8 v-8 h-12 a10 10 0 0 1 -10 -10 v-30 a10 10 0 0 1 10 -10 z"
        transform="translate(0 3)" className="fill-foreground/[0.06]" />
      <path d="M126 28 h84 a10 10 0 0 1 10 10 v30 a10 10 0 0 1 -10 10 h-62 l-10 8 v-8 h-12 a10 10 0 0 1 -10 -10 v-30 a10 10 0 0 1 10 -10 z"
        className="fill-card stroke-border" strokeWidth={1} />
      <Bar x={128} y={39} w={74} />
      <Bar x={128} y={47} w={60} />
      <rect x={128} y={58} width={44} height={11} rx={5.5} {...SOFT} />
      <Bar x={134} y={62} w={32} h={3} {...ACCENT} className="" />
    </>
  )
}

const SCENES: Record<Scene, () => ReactNode> = {
  chart: ChartScene, mail: MailScene, calendar: CalendarScene, receipt: ReceiptScene, checklist: ChecklistScene, document: DocumentScene,
}
