// 실행 입력값 변환: 화면은 글자로 받고, 보낼 때 입력 정의(FieldDef.type)대로 숫자·참거짓으로 바꾼다.
import type { FieldDef } from '@/api/types'

export type Scalar = string | number | boolean

export function toScalars(fields: FieldDef[], values: Record<string, string>): Record<string, Scalar> {
  return Object.fromEntries(fields.map((f) => {
    const v = values[f.key] ?? ''
    return [f.key, f.type === 'number' ? Number(v) : f.type === 'boolean' ? v === 'true' : v]
  }))
}

export function fromScalars(values: Record<string, Scalar> | undefined): Record<string, string> {
  return Object.fromEntries(Object.entries(values ?? {}).map(([k, v]) => [k, String(v)]))
}
