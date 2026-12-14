export { cn } from "cn"

const timeFmt = new Intl.DateTimeFormat("ko-KR", { month: "numeric", day: "numeric", hour: "2-digit", minute: "2-digit" })

export function formatTime(iso: string | null | undefined) {
  return iso ? timeFmt.format(new Date(iso)) : "-"
}

export function errorMessage(e: unknown) {
  return e instanceof Error ? e.message : String(e)
}

export const SCOPE: Record<"personal" | "dept" | "company", string> = { personal: "개인", dept: "부서", company: "전사" }
// 정책 결정 (policy_rule.decision, audit_log.decision)
export const DECISION = { allow: { label: "허용", variant: "outline" }, ask: { label: "승인 필요", variant: "secondary" }, deny: { label: "거부", variant: "destructive" } } as const
// 승인 결과 (approval_request.status, audit_log.approval)
export const APPROVAL_STATUS: Record<string, string> = { pending: "대기", approved: "승인", rejected: "거절", expired: "만료", cancelled: "취소" }
