// 라이트/다크 모드: <html class="dark"> 를 바꾸고 이 브라우저에 기억한다. 처음엔 OS 설정을 따른다.
import { useSyncExternalStore } from 'react'

export type Theme = 'light' | 'dark'

const KEY = 'agent-builder.theme'
const listeners = new Set<() => void>()

function read(): Theme {
  try {
    const saved = localStorage.getItem(KEY)
    if (saved === 'light' || saved === 'dark') return saved
  } catch { /* 저장소를 못 쓰면 OS 설정으로 */ }
  return matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'light'
}

let current = read()
document.documentElement.classList.toggle('dark', current === 'dark')

export function setTheme(theme: Theme) {
  current = theme
  document.documentElement.classList.toggle('dark', theme === 'dark')
  try { localStorage.setItem(KEY, theme) } catch { /* 저장 못 해도 화면은 바뀜 */ }
  listeners.forEach((listener) => listener())
}

export function useTheme(): Theme {
  return useSyncExternalStore(
    (listener) => { listeners.add(listener); return () => { listeners.delete(listener) } },
    () => current,
  )
}
