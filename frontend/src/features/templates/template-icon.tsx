// 템플릿 카드 아이콘.
// 1) 템플릿을 저장할 때 모델이 아이콘 묶음(backend/config/template_icons.yaml)에서 고른 spec.icon
// 2) 없으면 템플릿에 든 도구로 고른다 — MCP 서버 브랜드 마크(gmail 등) → 도구 분류(tools 의 domain) 상징 → 기본 아이콘.
//    준비 중 템플릿은 핵심 도구가 서버에 없어 남은 보조 도구로 고르면 엉뚱해지므로 기본 아이콘을 쓴다.
// Gmail 을 쓰는 템플릿은 모델이 고른 것보다 Gmail 마크를 먼저 쓴다 (어떤 서비스와 이어지는지가 더 잘 보인다).
import {
  AlarmClock, Banknote, Bell, BookOpenText, Briefcase, Building, Calculator, CalendarDays, ChartColumn, ChartLine, ChartPie,
  ClipboardCheck, ClipboardList, Clock, Coins, CreditCard, Database, FileSearch, FileText, Files, Globe, GraduationCap,
  Handshake, HardDrive, Headset, HeartPulse, Image, Inbox, Landmark, Languages, LayoutTemplate, Mail, MapPin,
  MessageSquare, Newspaper, PenLine, Phone, PiggyBank, Plug, Presentation, Receipt, Scale, Search, Send, Sheet,
  ShieldCheck, Sparkles, Table, Target, TrendingUp, Truck, UserCheck, Users, Wallet, Workflow, type LucideIcon,
} from 'lucide-react'
import type { AgentTemplate, Catalog } from '@/api/types'

// 아이콘 묶음 키 → 그림. backend/config/template_icons.yaml 의 icons 와 같은 키 (한쪽에 더하면 다른 쪽에도)
export const TEMPLATE_ICONS: Record<string, LucideIcon> = {
  calculator: Calculator, 'calendar-days': CalendarDays, clock: Clock, 'alarm-clock': AlarmClock, mail: Mail, send: Send,
  inbox: Inbox, 'message-square': MessageSquare, headset: Headset, phone: Phone, 'book-open-text': BookOpenText,
  'file-text': FileText, 'file-search': FileSearch, files: Files, 'pen-line': PenLine, 'clipboard-check': ClipboardCheck,
  'clipboard-list': ClipboardList, scale: Scale, 'shield-check': ShieldCheck, landmark: Landmark, banknote: Banknote,
  wallet: Wallet, 'piggy-bank': PiggyBank, 'credit-card': CreditCard, receipt: Receipt, coins: Coins,
  'trending-up': TrendingUp, 'chart-line': ChartLine, 'chart-column': ChartColumn, 'chart-pie': ChartPie, table: Table,
  sheet: Sheet, presentation: Presentation, newspaper: Newspaper, globe: Globe, building: Building, users: Users,
  'user-check': UserCheck, briefcase: Briefcase, handshake: Handshake, target: Target, bell: Bell, search: Search,
  database: Database, workflow: Workflow, sparkles: Sparkles, languages: Languages, image: Image, 'map-pin': MapPin,
  'graduation-cap': GraduationCap, 'heart-pulse': HeartPulse, truck: Truck, 'hard-drive': HardDrive,
}

// 도구 분류(백엔드 ToolSpec.domain) → 상징 (모델이 고른 아이콘이 없을 때)
const DOMAIN_ICON: Record<string, LucideIcon> = {
  계산: Calculator, 날짜: CalendarDays, 문서: BookOpenText, 메일: Mail, 여신: Landmark, 심사: ClipboardCheck, 시장: TrendingUp, 드라이브: HardDrive, 예약: AlarmClock, '외부 MCP': Plug,
}

function GmailMark({ className }: { className?: string }) {
  return (
    <svg viewBox="0 0 24 24" className={className} aria-hidden>
      <path fill="#4285F4" d="M3.5 19H6.5V10.2L2 6.8V17.5A1.5 1.5 0 0 0 3.5 19z" />
      <path fill="#34A853" d="M17.5 19h3a1.5 1.5 0 0 0 1.5-1.5V6.8l-4.5 3.4z" />
      <path fill="#FBBC04" d="M17.5 5.2v5l4.5-3.4V5.6c0-1.6-1.8-2.5-3.1-1.5z" />
      <path fill="#EA4335" d="M6.5 10.2V5.2L12 9.3l5.5-4.1v5L12 14.3z" />
      <path fill="#C5221F" d="M2 5.6v1.2l4.5 3.4v-5L5.1 4.1C3.8 3.1 2 4 2 5.6z" />
    </svg>
  )
}

// MCP 서버 이름 → 브랜드 마크
const BRAND: Record<string, (p: { className?: string }) => React.ReactElement> = { gmail: GmailMark }

export function TemplateIcon({ template, catalog, className }: { template: AgentTemplate; catalog?: Catalog; className?: string }) {
  const tools = new Map((catalog?.tools ?? []).map((tool) => [tool.id, tool]))
  const brand = template.spec.tools.map((id) => tools.get(id)?.mcp_server).find((server) => server && BRAND[server])
  if (brand) { const Brand = BRAND[brand]; return <Brand className={className} /> }
  const Picked = template.spec.icon ? TEMPLATE_ICONS[template.spec.icon] : undefined
  if (Picked) return <Picked className={className} aria-hidden />
  for (const id of template.ready ? template.spec.tools : []) {
    const tool = tools.get(id)
    if (!tool) continue
    const Brand = tool.mcp_server ? BRAND[tool.mcp_server] : undefined
    if (Brand) return <Brand className={className} />
    const Icon = tool.category ? DOMAIN_ICON[tool.category] : undefined
    if (Icon) return <Icon className={className} aria-hidden />
  }
  return <LayoutTemplate className={className} aria-hidden />
}
