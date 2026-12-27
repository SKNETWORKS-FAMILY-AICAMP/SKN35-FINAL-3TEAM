// 정책 규칙의 조건(PolicyCondition)을 관리자가 읽을 수 있는 말로 바꾼다. 예: envelope.label gte 3 → '읽은 문서 등급: 3등급 이상', tool.effect eq read → '읽기 작업'
// 경로 이름은 backend/src/permission/contracts.py 의 Condition 설명과 같다. 모르는 경로와 값은 적힌 그대로 보여 준다.
import type { PolicyCondition } from '@/api/types'
import type { useT } from '@/lib/i18n'

type T = ReturnType<typeof useT>
export type DepartmentNames = Map<number, string>

const ATTR: Record<string, string> = {
  'tool.effect': '작업 종류', 'tool.domain': '도구 분류', 'agent.role': '워크플로 역할', 'agent.effects': '이 역할에 허용된 작업',
  'envelope.label': '읽은 문서 등급', 'envelope.held': '검증 보류', 'recipient.external': '외부로 보냄', 'recipient.clearance': '받는 사람 등급',
  'env.business_hours': '업무 시간', 'content.risk': '보낼 글의 위험 분류', 'content.checked': '보낼 글 검사 마침', 'destination.server': '연결 서버',
  'principal.dept_id': '부서', 'principal.dept_ids': '부서', 'principal.security_grade': '보안 등급', 'principal.user_id': '사번', 'principal.roles': '역할',
}
const VALUE: Record<string, Record<string, string>> = {
  'tool.effect': { read: '읽기', write: '쓰기', send: '발송' },
  'agent.role': { lookup: '조회', maker: '작성', checker: '검증', executor: '실행' },
}
const GRADE = ['envelope.label', 'recipient.clearance', 'principal.security_grade']
const DEPARTMENT = ['principal.dept_id', 'principal.dept_ids']
const SENTENCE: Record<PolicyCondition['op'], string> = {
  eq: '{name}: {value}', in: '{name}: {value}', ne: '{name}: {value} 아님', not_in: '{name}: {value} 제외', contains: '{name}: {value} 포함',
  gt: '{name}: {value} 초과', gte: '{name}: {value} 이상', lt: '{name}: {value} 미만', lte: '{name}: {value} 이하',
}
// 값만 적어도 뜻이 통하는 조건은 이름을 빼고 짧게 (eq·in 일 때)
const SHORT: Record<string, string> = { 'principal.dept_id': '{value}', 'principal.dept_ids': '{value}', 'tool.domain': '{value} 도구', 'tool.effect': '{value} 작업' }
const SHOWN = 2 // 값이 많으면 앞의 몇 개만 적고 나머지는 수로 줄인다

const ctx = '정책'
const attrName = (t: T, attr: string) => (ATTR[attr] ? t(ATTR[attr], undefined, ctx) : attr.startsWith('args.') ? t('입력값 {name}', { name: attr.slice(5) }, ctx) : attr)

function valueText(t: T, attr: string, value: unknown, departments?: DepartmentNames, full = false): string {
  if (Array.isArray(value)) {
    if (!value.length) return t('없음')
    if (DEPARTMENT.includes(attr)) {
      if (!departments) return t('{n}곳', { n: value.length }, ctx)
      if (departments.size && [...departments.keys()].every((id) => value.includes(id))) return t('모든 부서', undefined, ctx)
    }
    const shown = full ? value.length : SHOWN
    const names = value.slice(0, shown).map((v) => valueText(t, attr, v, departments)).join(', ')
    return value.length > shown ? t(DEPARTMENT.includes(attr) ? '{names} 외 {n}곳' : '{names} 외 {n}개', { names, n: value.length - shown }, ctx) : names
  }
  if (typeof value === 'boolean') return value ? t('예') : t('아니요')
  if (typeof value === 'number' && GRADE.includes(attr)) return t('{n}등급', { n: value })
  if (typeof value === 'number' && DEPARTMENT.includes(attr)) return departments?.get(value) ?? String(value)
  if (typeof value !== 'string') return JSON.stringify(value)
  const known = VALUE[attr]?.[value]
  return known || attr === 'tool.domain' ? t(known ?? value, undefined, ctx) : value
}

export const usesDepartments = (conditions: PolicyCondition[] | null | undefined) => !!conditions?.some((c) => DEPARTMENT.includes(c.attr))

// full: 줄이지 않고 값을 모두 적는다 (마우스를 올렸을 때 보이는 설명)
export function conditionText(t: T, c: PolicyCondition, departments?: DepartmentNames, full = false): string {
  const name = attrName(t, c.attr)
  // 빈 목록과 견주는 조건은 있음·없음으로 적는다 (content.risk ne [] → 위험 분류가 있음)
  if (!c.value_from && Array.isArray(c.value) && !c.value.length && (c.op === 'eq' || c.op === 'ne')) return t('{name}: {value}', { name, value: c.op === 'eq' ? t('없음') : t('있음', undefined, ctx) }, ctx)
  const value = c.value_from ? attrName(t, c.value_from) : valueText(t, c.attr, c.value, departments, full)
  if (!full && !c.value_from && SHORT[c.attr] && (c.op === 'eq' || c.op === 'in')) return t(SHORT[c.attr], { value }, ctx)
  return t(SENTENCE[c.op], { name, value }, ctx)
}
