// 채팅 첨부 상태 (입력칸 하나당 하나): 고르면 바로 올리고(POST /api/attachments), 서버가 다 읽을 때까지 3초마다 상태를 다시 묻는다.
// 다 읽은(ready) 파일만 보낼 수 있다. 일부만 읽힌(partial) 파일은 '읽힌 부분만 쓰기'를 눌러야 ready 가 된다.
import { useEffect, useRef, useState } from 'react'
import { toast } from 'sonner'
import { ATTACHMENT_LIMIT, userApi, type Attachment } from '@/api/user-extra'
import { errorMessage } from '@/lib/utils'

export type Slot = { key: string; filename: string; item?: Attachment; uploading?: boolean; fresh?: boolean } // fresh: 이 입력칸에서 막 올린 파일

export const STATUS_TEXT: Record<Attachment['status'], string> = { processing: '읽는 중', ready: '준비됨', partial: '일부만 읽힘', failed: '읽지 못함' }

function checkFile(file: File): string | null {
  const dot = file.name.lastIndexOf('.')
  const ext = dot >= 0 ? file.name.slice(dot).toLowerCase() : ''
  if (!ATTACHMENT_LIMIT.extensions.includes(ext)) return `${file.name}: 올릴 수 없는 형식이에요.`
  if (file.size > ATTACHMENT_LIMIT.maxBytes) return `${file.name}: 20MB보다 커서 올릴 수 없어요.`
  return null
}

// 입력칸이 쓰는 첨부 상태: 칩 목록, 보낼 수 있는 id, 아직 못 보내는 이유
export function useAttachmentTray() {
  const [slots, setSlots] = useState<Slot[]>([])
  const live = useRef(slots)
  useEffect(() => { live.current = slots })

  const waiting = slots.some((s) => s.uploading || s.item?.status === 'processing')
  useEffect(() => {
    if (!waiting) return
    const timer = setInterval(() => {
      const ids = live.current.filter((s) => s.item?.status === 'processing').map((s) => s.item!.id)
      ids.forEach((id) => {
        userApi.attachments.get(id)
          .then((fresh) => setSlots((cur) => cur.map((s) => (s.item?.id === id ? { ...s, item: fresh } : s))))
          .catch(() => { /* 다음 번에 다시 묻는다 */ })
      })
    }, 3000)
    return () => clearInterval(timer)
  }, [waiting])

  function add(files: File[]) {
    const room = ATTACHMENT_LIMIT.maxPerMessage - live.current.length
    if (files.length > room) toast.error(`한 메시지에 파일은 ${ATTACHMENT_LIMIT.maxPerMessage}개까지 붙일 수 있어요.`)
    for (const file of files.slice(0, Math.max(0, room))) {
      const bad = checkFile(file)
      if (bad) { toast.error(bad); continue }
      const key = `up-${Date.now()}-${file.name}`
      setSlots((cur) => [...cur, { key, filename: file.name, uploading: true }])
      userApi.attachments.upload(file)
        .then((item) => setSlots((cur) => cur.map((s) => (s.key === key ? { key: `a-${item.id}`, filename: item.filename, item, fresh: true } : s))))
        .catch((e) => { toast.error(errorMessage(e)); setSlots((cur) => cur.filter((s) => s.key !== key)) })
    }
  }

  function pick(items: Attachment[]) {
    const have = new Set(live.current.map((s) => s.item?.id))
    const fresh = items.filter((a) => !have.has(a.id)).slice(0, ATTACHMENT_LIMIT.maxPerMessage - live.current.length)
    setSlots((cur) => [...cur, ...fresh.map((item) => ({ key: `a-${item.id}`, filename: item.filename, item }))])
  }

  // 칩에서 뺀다. 이번에 막 올린 파일은 서버에서도 지우고, 예전에 올린 파일은 칩에서만 뺀다.
  function drop(slot: Slot) {
    setSlots((cur) => cur.filter((s) => s.key !== slot.key))
    if (slot.fresh && slot.item) userApi.attachments.remove(slot.item.id).catch((e) => toast.error(errorMessage(e)))
  }

  async function acceptPartial(id: number) {
    try {
      const fresh = await userApi.attachments.acceptPartial(id)
      setSlots((cur) => cur.map((s) => (s.item?.id === id ? { ...s, item: fresh } : s)))
    } catch (e) { toast.error(errorMessage(e)) }
  }

  const blocking = slots.find((s) => s.uploading || s.item?.status !== 'ready')
  return {
    slots, add, pick, drop, acceptPartial,
    clear: () => setSlots([]),
    ready: slots.flatMap((s) => (s.item?.status === 'ready' ? [{ id: s.item.id, filename: s.item.filename }] : [])),
    blocked: blocking ? (blocking.uploading || blocking.item?.status === 'processing' ? '파일을 다 읽으면 보낼 수 있어요.'
      : blocking.item?.status === 'partial' ? '일부만 읽힌 파일을 확인해 주세요.' : '읽지 못한 파일을 빼 주세요.') : null,
    full: slots.length >= ATTACHMENT_LIMIT.maxPerMessage,
  }
}

export type AttachmentTray = ReturnType<typeof useAttachmentTray>

