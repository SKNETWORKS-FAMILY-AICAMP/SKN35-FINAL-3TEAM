// 실행 입력값 변환: 화면은 글자로 받고, 보낼 때 입력 정의(FieldDef.type)대로 숫자·참거짓으로 바꾼다. 파일은 올린 첨부의 id 다.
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

export const isNumber = (v: string) => v.trim() !== '' && Number.isFinite(Number(v))

// 실행할 수 있게 다 채웠는지: 숫자는 모양이 맞아야 하고, 참/거짓 말고는 비워 둘 수 없다 (서버 _check_inputs 와 같은 규칙)
export const inputsReady = (fields: FieldDef[], values: Record<string, string>) =>
  fields.every((f) => f.type === 'boolean' || (f.type === 'number' ? isNumber : (v: string) => !!v.trim())(values[f.key] ?? ''))
