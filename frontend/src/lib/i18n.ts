// 한/영 전환: 고른 언어를 이 브라우저에 기억하고 <html lang> 을 바꾼다. 처음엔 한국어.
// 쓰는 법: const t = useT(); t('홈') → 영어면 EN['홈'], 번역이 없으면 한국어 그대로 보인다.
// 값 끼우기: t('{name}님', { name }) — 한국어 원문과 영어 번역 양쪽에 같은 {이름}을 쓴다.
// 같은 한국어가 자리마다 영어가 다르면 문맥을 붙인다: t('취소', undefined, '상태') → EN['취소@상태'] ('Cancelled'), 없으면 EN['취소'] ('Cancel').
// 번역은 i18n-en.ts 한 곳에 한국어 원문을 키로 모은다. 화면을 옮길 때 그 화면 문구만 t() 로 감싸고 거기에 영어를 더하면 된다.
// 채팅(작업 채팅 화면, 빌더 시험 대화, 템플릿 미리보기 대화)은 언제나 한국어: <KoreanOnly> 안에서는 언어를 골라도 t() 가 한국어를 돌려준다.
// 문자열을 만드는 일반 함수(포맷터 등)는 t 를 인자로 받아 쓴다. getLang() 같은 전역 읽기는 KoreanOnly 를 모르니 쓰지 않는다.
import { createContext, createElement, useContext, useSyncExternalStore, type ReactNode } from 'react'
import { EN } from './i18n-en'

export type Lang = 'ko' | 'en'
export type Vars = Record<string, string | number>

const KEY = 'agent-builder.lang'
const listeners = new Set<() => void>()

function read(): Lang {
  try { return localStorage.getItem(KEY) === 'en' ? 'en' : 'ko' } catch { return 'ko' }
}

let current = read()
document.documentElement.lang = current

export function setLang(lang: Lang) {
  current = lang
  document.documentElement.lang = lang
  try { localStorage.setItem(KEY, lang) } catch { /* 저장 못 해도 화면은 바뀜 */ }
  listeners.forEach((listener) => listener())
}

const KoreanOnlyContext = createContext(false)

// 이 안의 화면은 고른 언어와 상관없이 한국어로 보인다 (채팅)
export function KoreanOnly({ children }: { children: ReactNode }) {
  return createElement(KoreanOnlyContext.Provider, { value: true }, children)
}

// 고른 언어 (전환 단추가 보여 줄 값). 화면 글자는 useT() 로 — KoreanOnly 를 따른다
export function useChosenLang(): Lang {
  return useSyncExternalStore(
    (listener) => { listeners.add(listener); return () => { listeners.delete(listener) } },
    () => current,
  )
}

export function useLang(): Lang {
  const koreanOnly = useContext(KoreanOnlyContext)
  const chosen = useChosenLang()
  return koreanOnly ? 'ko' : chosen
}

// 고른 언어를 컴포넌트 밖(날짜 포맷 등)에서 읽는다. KoreanOnly 를 모르므로 채팅 안에서 쓰는 곳은 useLang() 값을 넘긴다
export const getChosenLang = (): Lang => current

export function translate(lang: Lang, ko: string, vars?: Vars, context?: string): string {
  const text = lang === 'en' ? (context ? EN[`${ko}@${context}`] : undefined) ?? EN[ko] ?? ko : ko
  return vars ? text.replace(/\{(\w+)\}/g, (match, name: string) => (name in vars ? String(vars[name]) : match)) : text
}

export type T = (ko: string, vars?: Vars, context?: string) => string

export function useT(): T {
  const lang = useLang()
  return (ko: string, vars?: Vars, context?: string) => translate(lang, ko, vars, context)
}
