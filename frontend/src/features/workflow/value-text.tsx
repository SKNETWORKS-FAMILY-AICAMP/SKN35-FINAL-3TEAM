// 앞 단계 값을 칩으로 보여 주는 글 칸. 저장되는 값은 그대로 '…{{n1.result}}…' 글이다.
// '{' 를 치거나 빈칸 뒤에 '/' 를 치면 커서 자리에 값 목록이 뜨고, 이어 치는 글자로 좁혀 고른다.
// 아래 '+ 앞 단계 값 넣기'를 눌러도 같은 목록이 뜨고, 고른 값은 마지막 커서 자리에 칩으로 들어간다.
import { useLayoutEffect, useRef, useState, type KeyboardEvent } from 'react'
import { useT } from '@/lib/i18n'
import { cn } from '@/lib/utils'

export type ValueOption = { path: string; label: string }

const TOKEN = /\{\{\s*([^{}]+?)\s*\}\}/g
const CARET = '\u200B' // 칩 바로 뒤에 커서를 둘 자리 (저장할 때 뺀다)
const MENU = { w: 288, h: 256 } // 값 목록 크기 (w-72 · max-h-64) — 화면 밖으로 나가지 않게 자리 잡을 때 쓴다
const CHIP = 'mx-0.5 inline-flex items-center rounded-md bg-primary/10 px-1.5 align-baseline text-xs leading-5 font-medium text-primary'

function chip(path: string, label: string) {
  const el = document.createElement('span')
  el.contentEditable = 'false'
  el.dataset.path = path
  el.title = `{{${path}}}`
  el.className = CHIP
  el.textContent = label
  return el
}

function fill(root: HTMLElement, value: string, labelOf: (path: string) => string) {
  root.replaceChildren()
  let last = 0
  for (const m of value.matchAll(TOKEN)) {
    if (m.index > last) root.append(value.slice(last, m.index))
    root.append(chip(m[1], labelOf(m[1])), CARET) // 칩 뒤에 커서가 들어갈 자리를 둔다 (끝에 있는 칩 뒤에도 칠 수 있게)
    last = m.index + m[0].length
  }
  if (last < value.length) root.append(value.slice(last))
}

function read(root: Node): string {
  let out = ''
  root.childNodes.forEach((n) => {
    if (n.nodeType === Node.TEXT_NODE) out += n.textContent ?? ''
    else if (n instanceof HTMLElement) {
      if (n.dataset.path) out += `{{${n.dataset.path}}}`
      else if (n.tagName === 'BR') out += '\n'
      else {
        if (out && !out.endsWith('\n')) out += '\n' // 브라우저가 줄바꿈을 div 로 넣은 경우
        out += read(n)
      }
    }
  })
  return out.replaceAll(CARET, '')
}

const textOf = (root: HTMLElement) => {
  const v = read(root)
  return root.lastChild?.nodeName === 'BR' ? v.replace(/\n$/, '') : v // 끝의 빈 줄 자리표 <br> 은 값이 아니다
}

type Menu = { top: number; left: number; query: string; trigger: { node: Text; offset: number } | null }

export function ValueText({ value, onChange, options, rows, placeholder, invalid }: {
  value: string; onChange: (v: string) => void; options: ValueOption[]; rows?: number; placeholder?: string; invalid?: boolean
}) {
  const t = useT()
  const ref = useRef<HTMLDivElement>(null)
  const last = useRef<string | null>(null) // 이 칸이 마지막으로 내보낸 값 (밖에서 바뀐 값만 다시 그린다)
  const saved = useRef<Range | null>(null)
  const [menu, setMenu] = useState<Menu | null>(null)
  const [active, setActive] = useState(0)
  const labelOf = (path: string) => options.find((o) => o.path === path)?.label ?? (path === 'item' ? t('항목') : path)
  const labelKey = options.map((o) => `${o.path}=${o.label}`).join('|')

  useLayoutEffect(() => {
    const root = ref.current
    if (!root) return
    if (value !== last.current) {
      fill(root, value, labelOf)
      last.current = value
    } else {
      root.querySelectorAll<HTMLElement>('[data-path]').forEach((el) => { el.textContent = labelOf(el.dataset.path!) })
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps -- labelOf 는 labelKey 로 바뀐다
  }, [value, labelKey])

  const emit = () => {
    const v = textOf(ref.current!)
    last.current = v
    onChange(v)
  }
  const caret = () => {
    const sel = window.getSelection()
    const r = sel?.rangeCount ? sel.getRangeAt(0) : null
    return r && ref.current?.contains(r.startContainer) ? r : null
  }
  const remember = () => { const r = caret(); if (r) saved.current = r.cloneRange() }

  const shown = menu
    ? options.filter((o) => !menu.query || `${o.label} ${o.path}`.toLowerCase().includes(menu.query.toLowerCase()))
    : []

  const pick = (path: string) => {
    const root = ref.current!
    const range = document.createRange()
    const now = caret()
    if (menu?.trigger && now) { // 친 '{' 와 거르려고 친 글자를 칩으로 바꾼다
      range.setStart(menu.trigger.node, menu.trigger.offset)
      range.setEnd(now.endContainer, now.endOffset)
    } else if (saved.current && root.contains(saved.current.startContainer)) {
      range.setStart(saved.current.startContainer, saved.current.startOffset)
      range.setEnd(saved.current.endContainer, saved.current.endOffset)
    } else {
      range.selectNodeContents(root)
      range.collapse(false)
    }
    range.deleteContents()
    const el = chip(path, labelOf(path))
    range.insertNode(el)
    const after = document.createTextNode(CARET)
    el.after(after)
    const at = document.createRange()
    at.setStart(after, 1)
    at.collapse(true)
    root.focus()
    window.getSelection()?.removeAllRanges()
    window.getSelection()?.addRange(at)
    saved.current = at.cloneRange()
    setMenu(null)
    emit()
  }

  const openAt = (rect: DOMRect, trigger: Menu['trigger']) => {
    setActive(0)
    const top = rect.bottom + 4 + MENU.h > window.innerHeight ? Math.max(8, rect.top - 4 - MENU.h) : rect.bottom + 4 // 아래가 모자라면 위로
    setMenu({ top, left: Math.max(8, Math.min(rect.left, window.innerWidth - MENU.w - 8)), query: '', trigger })
  }

  const onInput = (e: React.FormEvent<HTMLDivElement>) => {
    emit()
    remember()
    const typed = (e.nativeEvent as InputEvent).data
    const r = caret()
    if (!r || !(r.startContainer instanceof Text)) { setMenu(null); return }
    const node = r.startContainer
    const offset = r.startOffset
    const ch = node.data[offset - 1]
    const before = node.data.slice(0, offset - 1).replaceAll(CARET, '')
    if (typed && options.length && (ch === '{' || (ch === '/' && /(^|\s)$/.test(before)))) {
      openAt(r.getBoundingClientRect(), { node, offset: offset - 1 })
      return
    }
    if (menu?.trigger) {
      const query = menu.trigger.node === node && offset > menu.trigger.offset ? node.data.slice(menu.trigger.offset + 1, offset) : null
      if (query === null || /[\s{}]/.test(query)) setMenu(null)
      else { setMenu({ ...menu, query }); setActive(0) }
    }
  }

  const onKeyDown = (e: KeyboardEvent<HTMLDivElement>) => {
    if (menu) {
      if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
        e.preventDefault()
        setActive((i) => (shown.length ? (i + (e.key === 'ArrowDown' ? 1 : shown.length - 1)) % shown.length : 0))
        return
      }
      if ((e.key === 'Enter' || e.key === 'Tab') && shown[active]) { e.preventDefault(); pick(shown[active].path); return }
      if (e.key === 'Escape') { e.preventDefault(); setMenu(null); return }
    }
    if (e.key === 'Enter') {
      e.preventDefault()
      if (rows) { document.execCommand('insertLineBreak'); emit() }
    }
  }

  const onPaste = (e: React.ClipboardEvent<HTMLDivElement>) => {
    e.preventDefault()
    const text = e.clipboardData.getData('text/plain')
    document.execCommand('insertText', false, rows ? text : text.replace(/\s*\n\s*/g, ' '))
    if (!TOKEN.test(text)) return
    TOKEN.lastIndex = 0
    const root = ref.current!
    const v = textOf(root) // 붙여 넣은 {{…}} 도 칩으로 다시 그린다
    fill(root, v, labelOf)
    const end = document.createRange()
    end.selectNodeContents(root)
    end.collapse(false)
    window.getSelection()?.removeAllRanges()
    window.getSelection()?.addRange(end)
    last.current = v
    onChange(v)
  }

  return (
    <div className="space-y-1">
      <div
        ref={ref}
        role="textbox"
        aria-multiline={!!rows}
        aria-invalid={invalid || undefined}
        aria-placeholder={placeholder && t(placeholder)}
        data-placeholder={placeholder ? t(placeholder) : ''}
        contentEditable
        suppressContentEditableWarning
        tabIndex={0}
        spellCheck={false}
        style={rows ? { minHeight: `${rows * 1.5 + 1}rem` } : undefined}
        className={cn(
          'w-full min-w-0 rounded-md border border-input bg-transparent px-3 py-1.5 text-sm break-words whitespace-pre-wrap shadow-xs outline-none',
          'focus-visible:border-ring focus-visible:ring-[3px] focus-visible:ring-ring/50 aria-invalid:border-destructive',
          'empty:before:text-muted-foreground empty:before:content-[attr(data-placeholder)]',
          !rows && 'min-h-8',
        )}
        onInput={onInput}
        onKeyDown={onKeyDown}
        onKeyUp={remember}
        onMouseUp={remember}
        onPaste={onPaste}
        onBlur={() => setMenu(null)}
      />
      {options.length > 0 && (
        <button type="button" className="rounded-md border border-dashed px-2 py-0.5 text-xs text-muted-foreground hover:border-primary hover:text-primary"
          onMouseDown={(e) => e.preventDefault()}
          onClick={(e) => (menu ? setMenu(null) : openAt(e.currentTarget.getBoundingClientRect(), null))}>
          {t('+ 앞 단계 값 넣기')}
        </button>
      )}
      {menu && (
        <div role="listbox" aria-label={t('앞 단계 값')} style={{ top: menu.top, left: menu.left }}
          className="fixed z-50 max-h-64 w-72 overflow-auto rounded-md border bg-popover p-1 text-sm text-popover-foreground shadow-md"
          onMouseDown={(e) => e.preventDefault()}>
          {shown.length ? shown.map((o, i) => (
            <button key={o.path} type="button" role="option" aria-selected={i === active}
              className={cn('grid w-full rounded px-2 py-1 text-left', i === active ? 'bg-accent text-accent-foreground' : 'hover:bg-accent/60')}
              onMouseEnter={() => setActive(i)} onClick={() => pick(o.path)}>
              <span className="truncate">{o.label}</span>
              <span className="truncate font-mono text-[11px] text-muted-foreground">{o.path}</span>
            </button>
          )) : <p className="px-2 py-1.5 text-xs text-muted-foreground">{t('맞는 값이 없어요.')}</p>}
        </div>
      )}
    </div>
  )
}
