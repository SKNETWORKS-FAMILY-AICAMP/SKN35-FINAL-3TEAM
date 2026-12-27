// 소개 페이지 맨 위 첫 화면. 스크롤하면 공이 흩어져 우리 화면으로 바뀐다(순서는 hero-scroll.ts, 모양은 hero.css).
// 3D(WebGL2)를 못 쓰는 브라우저에서는 멈춘 그림과 홈 화면 사진으로 보여 준다.
import { useEffect, useRef, useState } from 'react'
import { LangSwitch } from '@/components/lang-toggle'
import { useT } from '@/lib/i18n'
import { startHeroScroll } from './hero-scroll'
import orbUrl from './images/orb-still.webp'
import homeUrl from './images/screen-home.jpg'
import { Wordmark } from './wordmark'
import './hero.css'

// 굵직한 세 장면에만 붙는 설명. 보이는 구간은 hero-scroll.ts 의 CAPTION_SPANS
const CAPTIONS = [
  ['필요한 에이전트는 직접 만듭니다', '지시문을 쓰고, 사용할 도구와 참고할 문서를 고르면 됩니다.'],
  ['워크플로 기능으로 업무 프로세스를 자동화합니다', '중간에 승인 단계를 넣으면 승인을 받은 뒤에 다음 단계로 넘어갑니다.'],
  ['로그인하면 바로 사용할 수 있습니다', '업무 도우미에게 질문하거나, 추천 템플릿에서 시작하면 됩니다.'],
]

// move: 스크롤 장면, calm: '동작 줄이기'(첫 장면과 마지막 장면만), still: 3D 없이 그림만
type Mode = 'move' | 'calm' | 'still'
function firstMode(): Mode {
  if (typeof WebGL2RenderingContext === 'undefined') return 'still'
  return window.matchMedia('(prefers-reduced-motion: reduce)').matches ? 'calm' : 'move'
}

export function LandingHero({ onLogin, paused }: { onLogin: () => void; paused: boolean }) {
  const t = useT()
  const tl = (ko: string) => t(ko, undefined, '랜딩')
  const [mode, setMode] = useState(firstMode)
  const track = useRef<HTMLDivElement>(null)
  const pausedRef = useRef(paused)
  const play = useRef<(() => void) | null>(null)
  useEffect(() => { pausedRef.current = paused }, [paused])

  useEffect(() => {
    const root = track.current
    if (mode === 'still' || !root) return
    const all = (name: string) => [...root.querySelectorAll<HTMLElement>(`.fh-${name}`)], one = (name: string) => all(name)[0]
    const scroll = startHeroScroll({
      track: root, hero: one('hero'), panel: one('panel'), vertical: one('vertical'), glow: one('glow'), orb: one('orb'), screens: one('screens'),
      copy: one('copy'), cards: all('card'), captions: all('caption'),
    }, { calm: mode === 'calm', paused: () => pausedRef.current, onFail: () => setMode('still') })
    play.current = scroll.play
    return scroll.stop
  }, [mode])

  return (
    <>
      <div ref={track} id="top" className={`fh-track ${mode}`}>
        <section className="fh-hero">
          <div className="fh-panel" />
          <div className="fh-glow" />
          <div className="fh-vertical" aria-hidden="true"><Wordmark text="ARGUS" /></div>
          <div className="fh-orb" aria-hidden="true"><img src={orbUrl} alt="" /></div>
          <header className="fh-header">
            <a className="fh-logo" href="#top" aria-label="Argus"><Wordmark text="ARGUS" /></a>
            <LangSwitch className="fh-lang" />
            <button type="button" className="fh-login" onClick={onLogin}>{tl('로그인')}</button>
          </header>
          <div className="fh-copy">
            <h1><span className="sr-only">Argus</span><Wordmark text="ARGUS" /></h1>
            <p className="fh-tag"><span className="sr-only">AI Agent Platform</span><Wordmark text="AI" /><Wordmark text="AGENT" /><Wordmark text="PLATFORM" /></p>
            <p>{tl('Argus는 임직원이 업무에 필요한 AI 에이전트를 직접 만들어 사용하는 사내 플랫폼입니다.')}<br />{tl('모든 에이전트는 회사의 권한 정책과 승인 절차에 따라 운영됩니다.')}</p>
            <div className="fh-buttons">
              <button type="button" className="fh-button" onClick={onLogin}>
                {tl('로그인')}
                <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><path d="M5 12h14M13 6l6 6-6 6" /></svg>
              </button>
            </div>
          </div>
          <ChartCard />
          <RingCard />
          <div className="fh-screens" aria-hidden="true" />
          {mode !== 'still' && CAPTIONS.map(([title, body]) => <div key={title} className="fh-caption"><h2>{tl(title)}</h2><p>{tl(body)}</p></div>)}
          {mode === 'move' && <button type="button" className="fh-play" onClick={() => play.current?.()}>{tl('자동으로 보기')}</button>}
        </section>
      </div>
      {mode === 'still' && (
        <section className="fh-fallback">
          <img src={homeUrl} alt={tl('Argus 홈 화면')} />
          <h2>{tl(CAPTIONS[2][0])}</h2>
          <p>{tl(CAPTIONS[2][1])}</p>
        </section>
      )}
    </>
  )
}

// 공 옆에 떠 있는 유리 카드 두 장. 글자·숫자 없이 그래프 느낌만 낸다
function ChartCard() {
  const bars = [17.6, 26.4, 22, 35.2, 26.4, 39.6, 30.8]
  return (
    <div className="fh-card chart" aria-hidden="true">
      <i style={{ width: '34%' }} /><i className="thin" style={{ width: '20%' }} />
      <svg viewBox="0 0 200 74" fill="none">
        <defs><linearGradient id="fh-line" x1="0" x2="1"><stop stopColor="#fff" stopOpacity=".35" /><stop offset="1" stopColor="#e9dcff" stopOpacity=".95" /></linearGradient></defs>
        <g fill="#fff" fillOpacity=".09">{bars.map((h, i) => <rect key={i} x={1 + i * 31.3} y={70 - h} width="10" height={h} rx="5" />)}</g>
        <path className="line" d="M6.0 44.1C16.4 40.3 26.9 32.6 37.3 32.6C47.7 32.6 58.2 38.3 68.6 38.3C79.0 38.3 89.5 22.5 99.9 22.5C110.3 22.5 120.8 31.1 131.2 31.1C141.6 31.1 152.1 15.3 162.5 15.3C172.9 15.3 183.4 18.2 193.8 19.6" pathLength="1" stroke="url(#fh-line)" strokeWidth="2" strokeLinecap="round" />
        <g className="dot" fill="#fff"><circle cx="162.5" cy="15.3" r="7" fillOpacity=".16" /><circle cx="162.5" cy="15.3" r="2.8" fillOpacity=".95" /></g>
      </svg>
    </div>
  )
}

function RingCard() {
  const arcs = [[.62, 96.18, 0], [.32, 31.72, -105.18], [.17, 14.75, -145.9]]
  return (
    <div className="fh-card ring" aria-hidden="true">
      <svg viewBox="0 0 68 68" fill="none">
        <g transform="rotate(-90 34 34)">
          {arcs.map(([opacity, length, offset]) => <circle key={offset} r="27" cx="34" cy="34" stroke="#efe6ff" strokeOpacity={opacity} strokeWidth="5" strokeLinecap="round" strokeDasharray={`${length} 169.65`} strokeDashoffset={offset} />)}
        </g>
      </svg>
      <div><i style={{ width: '92%', opacity: .42 }} /><i style={{ width: '64%', opacity: .27 }} /><i style={{ width: '44%', opacity: .17 }} /></div>
    </div>
  )
}
