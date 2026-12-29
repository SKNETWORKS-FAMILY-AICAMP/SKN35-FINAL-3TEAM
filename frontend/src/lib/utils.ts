import { getChosenLang, type Lang, type T } from "@/lib/i18n"

export { cn } from "cn"

// 옆 카드가 표보다 길 때 표의 줄을 늘려 아래 끝까지 채운다. 줄이 몇 개 없으면 한 줄이 너무 커지므로 FILL_ROWS 줄부터만
export const FILL_ROWS = 5
export const FILL_TABLE = "xl:[&_[data-slot=table-container]]:h-full xl:[&_table]:h-full"

const timeFmt = {
  ko: new Intl.DateTimeFormat("ko-KR", { month: "numeric", day: "numeric", hour: "2-digit", minute: "2-digit" }),
  en: new Intl.DateTimeFormat("en-US", { month: "short", day: "numeric", hour: "2-digit", minute: "2-digit" }),
}

// 고른 언어 모양으로 (채팅 안 카드는 useLang() 값을 넘겨 한국어로)
export function formatTime(iso: string | null | undefined, lang: Lang = getChosenLang()) {
  return iso ? timeFmt[lang].format(new Date(iso)) : "-"
}

// 가까운 날은 '오늘 09:00'처럼, 나머지는 '12. 24. 09:00'
const DAYS: Record<string, string> = { "-1": "어제", "0": "오늘", "1": "내일" }
export function formatDay(iso: string, t: T, lang: Lang = getChosenLang()) {
  const at = new Date(iso)
  const locale = lang === "ko" ? "ko-KR" : "en-US"
  const clock = { hour: "2-digit", minute: "2-digit", hourCycle: "h23" } as const
  const day = DAYS[Math.round((new Date(at).setHours(0, 0, 0, 0) - new Date().setHours(0, 0, 0, 0)) / 86_400_000)]
  return day ? `${t(day)} ${at.toLocaleTimeString(locale, clock)}` : at.toLocaleString(locale, { month: "numeric", day: "numeric", ...clock })
}

export function errorMessage(e: unknown) {
  return e instanceof Error ? e.message : String(e)
}

export const SCOPE: Record<"personal" | "dept" | "company", string> = { personal: "개인", dept: "부서", company: "전사" }
// 도구가 하는 일. 승인이 필요한지는 여기서 말하지 않는다 (정책 규칙이 받는 사람·부서까지 보고 정한다)
export const EFFECT: Record<"read" | "write" | "send", string> = { read: "읽기", write: "쓰기", send: "발송" }
// 정책 결정 (policy_rule.decision, audit_log.decision)
export const DECISION = { allow: { label: "허용", variant: "outline" }, ask: { label: "승인 필요", variant: "secondary" }, deny: { label: "거부", variant: "destructive" } } as const
// 승인 결과 (approval_request.status, audit_log.approval)
export const APPROVAL_STATUS: Record<string, string> = { pending: "대기", approved: "승인", rejected: "거절", expired: "만료", cancelled: "취소" }
// 기본 역할 (user_role.role). 직접 만든 화면 역할은 이름 그대로 보인다
export const ROLE_LABEL: Record<string, string> = { admin: "관리자", member: "직원", dept_head: "부서장" }
// 보안 등급 (users.security_grade · doc.security_grade, 숫자가 클수록 더 많이 본다)
export const GRADES = [1, 2, 3] as const // 서버 db/models.py 의 MAX_GRADE
export const GRADE_NAME: Record<number, string> = { 1: "일반", 2: "제한", 3: "기밀" }
