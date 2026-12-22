// [hm] 사내 문서 올리기 (routers/knowledge.py create_document). 관리자는 전사 문서, 부서장은 우리 부서 문서를 올린다.
// 분류는 서버 설정(app.yaml doc_categories)에서 받아 고르게 하고, 등급·역할·범위는 서버가 다시 검사한다.
// 올리면 적재 워커가 읽고, 다 읽으면 검색과 내 문서함(부서·전사 칸)에 나온다.
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useState, type FormEvent } from 'react'
import { toast } from 'sonner'
import { documentsApi } from '@/api/documents'
import { Button } from '@/components/ui/button'
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select'
import { useT } from '@/lib/i18n'
import { errorMessage } from '@/lib/utils'

type Scope = 'company' | 'dept'
const COPY: Record<Scope, { title: string; description: string; done: string }> = {
  company: { title: '전사 문서 올리기', description: '공개 범위는 전 직원으로 정해져요. 분류·등급이 맞지 않으면 서버가 이유를 알려 줘요.', done: '올렸어요. 처리가 끝나면 검색에 반영돼요.' },
  dept: { title: '부서 문서 올리기', description: '우리 부서 사람만 볼 수 있는 문서로 올라가요. 다 읽으면 내 문서함 부서 칸과 에이전트 지식 고르기에 나와요.', done: '올렸어요. 다 읽으면 부서 칸에 나와요.' },
}

export function UploadKnowledgeDialog({ scope, open, onOpenChange }: { scope: Scope; open: boolean; onOpenChange: (open: boolean) => void }) {
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent>{open && <UploadForm scope={scope} onClose={() => onOpenChange(false)} />}</DialogContent>
    </Dialog>
  )
}

// 열릴 때마다 새로 그려서 입력값이 비어 있게 한다
function UploadForm({ scope, onClose }: { scope: Scope; onClose: () => void }) {
  const t = useT()
  const qc = useQueryClient()
  const copy = COPY[scope]
  const [file, setFile] = useState<File | null>(null)
  const [title, setTitle] = useState('')
  const [category, setCategory] = useState('')
  const [grade, setGrade] = useState('')
  const [departmentId, setDepartmentId] = useState('')
  const categories = useQuery({ queryKey: ['doc-categories'], queryFn: documentsApi.categories, staleTime: Infinity })
  const departments = useQuery({ queryKey: ['managed-departments'], queryFn: documentsApi.deptDocs.departments, enabled: scope === 'dept' })
  const upload = useMutation({
    mutationFn: () => (scope === 'company' ? documentsApi.companyDocs : documentsApi.deptDocs)
      .upload({ file: file!, title, category, security_grade: Number(grade), department_id: scope === 'dept' ? Number(departmentId) : undefined }),
    onSuccess: () => {
      toast.success(t(copy.done))
      for (const key of ['company-docs', 'company-doc', 'library', 'documents']) void qc.invalidateQueries({ queryKey: [key] })
      onClose()
    },
    onError: (e) => toast.error(errorMessage(e)),
  })
  const ready = !!file && !!category && Number.isInteger(Number(grade)) && Number(grade) >= 1 && Number(grade) <= 5 && (scope !== 'dept' || !!departmentId)
  const submit = (e: FormEvent) => {
    e.preventDefault()
    if (ready && !upload.isPending) upload.mutate()
  }
  return (
    <form onSubmit={submit} className="grid gap-4">
      <DialogHeader>
        <DialogTitle>{t(copy.title)}</DialogTitle>
        <DialogDescription>{t(copy.description)}</DialogDescription>
      </DialogHeader>
      <div className="grid gap-1.5">
        <Label htmlFor="doc-file">{t('파일')}</Label>
        <Input id="doc-file" type="file" onChange={(e) => setFile(e.target.files?.[0] ?? null)} />
      </div>
      <div className="grid gap-1.5">
        <Label htmlFor="doc-title">{t('문서 이름 (비우면 파일 이름)')}</Label>
        <Input id="doc-title" value={title} maxLength={255} onChange={(e) => setTitle(e.target.value)} />
      </div>
      <div className="grid grid-cols-2 gap-3">
        <div className="grid gap-1.5">
          <Label>{t('분류')}</Label>
          <Select value={category} onValueChange={setCategory}>
            <SelectTrigger className="w-full"><SelectValue placeholder={t('분류 고르기')} /></SelectTrigger>
            <SelectContent>{categories.data?.categories.map((c) => <SelectItem key={c} value={c}>{c}</SelectItem>)}</SelectContent>
          </Select>
        </div>
        <div className="grid gap-1.5">
          <Label htmlFor="doc-grade">{t('보안 등급')}</Label>
          <Input id="doc-grade" type="number" min={1} max={5} step={1} value={grade} onChange={(e) => setGrade(e.target.value)} />
        </div>
      </div>
      {scope === 'dept' && <div className="grid gap-1.5">
        <Label>{t('관리 부서')}</Label>
        <Select value={departmentId} onValueChange={setDepartmentId}>
          <SelectTrigger className="w-full"><SelectValue placeholder={t('부서 고르기')} /></SelectTrigger>
          <SelectContent>{departments.data?.map((d) => <SelectItem key={d.id} value={String(d.id)}>{d.name}</SelectItem>)}</SelectContent>
        </Select>
      </div>}
      <DialogFooter>
        <Button type="button" variant="outline" onClick={onClose}>{t('취소')}</Button>
        <Button type="submit" disabled={!ready || upload.isPending}>{upload.isPending ? t('올리는 중…') : t('올리기')}</Button>
      </DialogFooter>
    </form>
  )
}
