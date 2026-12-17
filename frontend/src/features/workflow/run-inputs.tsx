// 실행 입력값 칸 (실행·시험 실행·트리거가 같이 쓴다). 값 변환은 run-input-values.ts
import type { FieldDef } from '@/api/types'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { useT } from '@/lib/i18n'

export function RunInputFields({ fields, values, onChange, disabled }: {
  fields: FieldDef[]; values: Record<string, string>; onChange: (v: Record<string, string>) => void; disabled?: boolean
}) {
  const t = useT()
  return fields.map((f) => (
    <div key={f.key} className="space-y-1">
      <Label>{f.key} <span className="text-xs font-normal text-muted-foreground">{f.description}</span></Label>
      <Input value={values[f.key] ?? ''} disabled={disabled} placeholder={f.type === 'boolean' ? t('true 또는 false') : undefined}
        inputMode={f.type === 'number' ? 'decimal' : undefined}
        onChange={(e) => onChange({ ...values, [f.key]: e.target.value })} />
    </div>
  ))
}
