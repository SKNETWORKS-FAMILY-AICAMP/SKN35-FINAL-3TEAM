// 첫 화면의 스크롤 순서: 보라 판이 번짐 → 공이 가운데로 → 알갱이 → 화면 네 장 → 워크플로 → 홈 화면.
// 그림은 orb-gl.ts(공)와 screens-gl.ts(화면 카드)가 그리고, 여기서는 스크롤 위치에 맞춰 무엇을 얼마나 보일지만 정한다.
import { createOrb, type Orb } from './orb-gl'
import { createScreens, type Screens, VIEW_HEIGHT } from './screens-gl'

export type HeroParts = {
  track: HTMLElement // 스크롤 길이를 만드는 바깥 틀
  hero: HTMLElement // 화면에 붙어 있는 한 화면
  panel: HTMLElement
  vertical: HTMLElement
  glow: HTMLElement
  orb: HTMLElement
  screens: HTMLElement
  copy: HTMLElement
  cards: HTMLElement[]
  captions: HTMLElement[]
}

// 설명 글이 보이는 구간(장면 진행 0~1). hero.tsx 의 CAPTIONS 와 차례가 같다: 화면 네 장, 워크플로, 홈 화면
const CAPTION_SPANS = [[.285, .455], [.59, .715], [.93, 2]]
// 설명을 읽을 수 있게 장면마다 스크롤 길이를 다르게 준다: 스크롤 위치 → 장면 진행
const SCROLL_AT = [0, .22, .43, .53, .71, .90, 1], SCENE_AT = [0, .25, .46, .58, .72, .92, 1]
const ORB_ONLY = .12 // 화면 카드 그림을 다 받기 전에는 여기까지만 진행한다
const PLAY_SECONDS = 21 // '자동으로 보기'로 처음부터 끝까지 걸리는 시간
const USER_MOVES = ['wheel', 'touchstart', 'keydown', 'pointerdown'] as const // 사용자가 직접 움직이면 자동 재생을 멈춘다

const clamp = (x: number) => (x < 0 ? 0 : x > 1 ? 1 : x)
const seg = (p: number, a: number, b: number) => clamp((p - a) / (b - a))
const ease = (x: number) => (x < .5 ? 4 * x * x * x : 1 - Math.pow(-2 * x + 2, 3) / 2)
const mix = (a: number, b: number, t: number) => a + (b - a) * t
function toScene(scroll: number) {
  for (let i = 1; i < SCROLL_AT.length; i++) if (scroll <= SCROLL_AT[i]) return mix(SCENE_AT[i - 1], SCENE_AT[i], seg(scroll, SCROLL_AT[i - 1], SCROLL_AT[i]))
  return 1
}

export function startHeroScroll(parts: HeroParts, options: { calm: boolean; paused: () => boolean; onFail: () => void }) {
  const { track, hero, panel, vertical, glow, orb: orbBox, screens: screensBox, copy, cards, captions } = parts
  const { calm } = options
  let orb: Orb | null = null, screens: Screens | null = null, stopped = false, raf = 0

  // 캔버스는 여기서 만들고 끝낼 때 지운다(화면을 다시 열어도 늘 새 캔버스에 그린다)
  const orbCanvas = document.createElement('canvas'), screensCanvas = document.createElement('canvas')
  orbBox.append(orbCanvas)
  screensBox.append(screensCanvas)

  // 값이 바뀔 때만 화면에 쓴다(넓은 배경을 매번 다시 칠하지 않도록)
  const written = new Map<HTMLElement, Record<string, string>>()
  type Prop = 'left' | 'right' | 'top' | 'width' | 'height' | 'borderRadius' | 'opacity' | 'visibility' | 'marginLeft' | 'marginTop' | 'animation' | 'transform'
  function put(el: HTMLElement, prop: Prop, value: string | number) {
    let seen = written.get(el)
    if (!seen) written.set(el, (seen = {}))
    const v = String(value)
    if (seen[prop] !== v) { seen[prop] = v; el.style[prop] = v }
  }
  function clear(el: HTMLElement) { el.style.cssText = ''; written.delete(el) }

  // 스크롤하기 전 자리(CSS 가 정한 자리)를 잰다
  let at = { w: 1, h: 1, panel: { x: 0, y: 0, w: 1, h: 1 }, orb: { x: 0, y: 0, size: 1 } }
  function measure() {
    clear(panel)
    clear(orbBox)
    const h = hero.getBoundingClientRect(), p = panel.getBoundingClientRect(), o = orbBox.getBoundingClientRect()
    at = {
      w: h.width, h: h.height,
      panel: { x: p.left - h.left, y: p.top - h.top, w: p.width, h: p.height },
      orb: { x: o.left - h.left + o.width / 2, y: o.top - h.top + o.height / 2, size: o.width },
    }
  }

  let quality = 1 // 느린 기기에서는 공의 선명도를 낮춘다
  function show(p: number, time: number, mouseX: number, mouseY: number) {
    const phone = at.w <= 820
    // 1) 보라 판이 화면 전체로 번지고 글은 비켜난다
    const spread = ease(seg(p, .015, .115)), text = 1 - seg(p, .012, .055), corner = `${mix(26, 0, spread)}px`
    put(panel, 'right', 'auto')
    put(panel, 'left', `${mix(at.panel.x, 0, spread)}px`)
    put(panel, 'top', `${mix(at.panel.y, 0, spread)}px`)
    put(panel, 'width', `${mix(at.panel.w, at.w, spread)}px`)
    put(panel, 'height', `${mix(at.panel.h, at.h, spread)}px`)
    put(panel, 'borderRadius', phone ? `${corner} 0 0 0` : `0 0 0 ${corner}`)
    put(copy, 'opacity', text)
    put(copy, 'visibility', text > 0 ? '' : 'hidden')
    put(copy, 'marginLeft', `${-60 * (1 - text)}px`)
    cards.forEach((card, i) => {
      const o = 1 - seg(p, .01 + i * .01, .05 + i * .01)
      put(card, 'animation', o < 1 ? 'none' : '')
      put(card, 'opacity', o)
      put(card, 'visibility', o > 0 ? '' : 'hidden')
    })
    put(vertical, 'opacity', 1 - seg(p, .03, .095))
    put(glow, 'opacity', seg(p, .10, .19))
    hero.classList.toggle('night', spread > .84)
    captions.forEach((caption, i) => {
      const [from, to] = CAPTION_SPANS[i], enter = seg(p, from, from + .014), o = Math.min(enter, 1 - seg(p, to - .012, to))
      put(caption, 'opacity', o)
      put(caption, 'visibility', o > 0 ? 'visible' : 'hidden')
      put(caption, 'transform', `translateY(${(14 * (1 - enter)).toFixed(1)}px)`)
    })
    // 2) 공이 가운데로 와서 알갱이가 된다. 공은 받침대까지 그린 네모 칸의 가운데보다 조금 위에 있다
    const go = ease(seg(p, .02, .125)), centerY = at.orb.y - .257 * at.orb.size / 2, visible = p < .215
    const dx = mix(0, at.w / 2 - at.orb.x, go), dy = mix(0, at.h * .47 - centerY, go)
    put(orbBox, 'visibility', visible ? 'visible' : 'hidden')
    put(orbBox, 'marginLeft', `${dx}px`)
    put(orbBox, 'marginTop', `${dy}px`)
    put(orbBox, 'opacity', 1 - seg(p, .17, .215))
    if (visible) orb?.draw(time, seg(p, .125, .205) * 1.02, ease(seg(p, .06, .17)) * 1.1, ease(seg(p, .03, .13)), mouseX, mouseY, quality)
    // 3) 알갱이가 우리 화면으로 모이고 화면 장면이 이어진다
    const on = p > .12 && !!screens
    put(screensBox, 'visibility', on ? 'visible' : 'hidden')
    if (!on) return
    const unit = VIEW_HEIGHT / at.h
    screens!.draw({
      p: clamp((p - .27) / .70), time, form: seg(p, .215, .282), burst: seg(p, .125, .285),
      origin: [(at.orb.x + dx - at.w / 2) * unit, -(centerY + dy - at.h / 2) * unit, 0, .571 * at.orb.size / 2 * unit],
      lift: phone ? 0 : mix(.13, .09, seg(p, .72, .92)) * seg(p, .25, .285),
      fadeMirror: phone ? 0 : seg(p, .88, .94), mouseX, mouseY,
    })
  }

  // 지금 스크롤 위치(0~1). 첫 화면이 위로 다 지나갔으면 null
  function scrolled() {
    const r = track.getBoundingClientRect(), room = r.height - at.h
    return r.bottom <= 0 ? null : room > 0 ? clamp(-r.top / room) : 0
  }

  let playing = false, played = 0
  function play() { playing = true; played = 0 }
  function stopPlaying() { playing = false }

  let current = -1, last = 0, frames = 0, slow = 0, mouseX = 0, mouseY = 0, targetX = 0, targetY = 0
  function frame(now: number) {
    raf = requestAnimationFrame(frame)
    let target = scrolled()
    if (target === null || options.paused()) { last = 0; if (target === null) current = 1; return }
    if (playing) {
      played = Math.min(screens ? 1 : ORB_ONLY, played + (last ? Math.min(100, now - last) : 0) / 1000 / PLAY_SECONDS)
      const { top, height } = track.getBoundingClientRect()
      window.scrollTo({ top: window.scrollY + top + played * (height - at.h), behavior: 'instant' })
      current = target = played
      if (played >= 1) playing = false
    }
    const limited = screens ? target : Math.min(target, ORB_ONLY)
    if (current < 0) current = limited
    const step = last ? Math.min(250, now - last) / 16.7 : 1
    if (last && document.hasFocus()) {
      frames++
      if (now - last > 42) slow++
      if (frames >= 60) { if (slow > 24 && quality > .5) quality *= .8; frames = slow = 0 }
    }
    last = now
    current += (limited - current) * (1 - Math.pow(.89, step))
    if (Math.abs(limited - current) < .0002) current = limited
    const follow = 1 - Math.pow(.95, step)
    mouseX += (targetX - mouseX) * follow
    mouseY += (targetY - mouseY) * follow
    show(toScene(current), 8 + now / 1000, mouseX, mouseY)
  }
  // '동작 줄이기'를 켠 사람에게는 움직임 없이 첫 장면과 마지막 장면만 보여 준다
  function still() { show(screens && (scrolled() ?? 1) > .5 ? 1 : 0, 8, 0, 0) }

  function onMove(e: PointerEvent) {
    if (e.pointerType === 'touch') return
    targetX = e.clientX / window.innerWidth * 2 - 1
    targetY = e.clientY / window.innerHeight * 2 - 1
  }
  const resized = new ResizeObserver(() => { if (!orb) return; measure(); if (calm) still() })

  createOrb(orbCanvas).then((made) => {
    if (stopped) return made.stop()
    orb = made
    orbBox.classList.add('drawn') // 미리 보여 주던 그림을 숨긴다
    measure()
    resized.observe(hero)
    if (calm) { still(); window.addEventListener('scroll', still, { passive: true }) }
    else {
      window.addEventListener('pointermove', onMove, { passive: true })
      for (const name of USER_MOVES) window.addEventListener(name, stopPlaying, { passive: true })
      raf = requestAnimationFrame(frame)
    }
    return createScreens(screensCanvas, calm).then((ready) => {
      if (stopped) return ready.stop()
      screens = ready
      if (calm) still()
    })
  }).catch((e) => { if (!stopped) { console.warn('첫 화면 3D 를 켜지 못해 그림으로 보여 줍니다.', e); stop(); options.onFail() } })

  function stop() {
    if (stopped) return
    stopped = true
    cancelAnimationFrame(raf)
    resized.disconnect()
    window.removeEventListener('scroll', still)
    window.removeEventListener('pointermove', onMove)
    for (const name of USER_MOVES) window.removeEventListener(name, stopPlaying)
    orb?.stop()
    screens?.stop()
    orbCanvas.remove()
    screensCanvas.remove()
    orbBox.classList.remove('drawn')
    hero.classList.remove('night')
    for (const el of [...written.keys()]) clear(el)
  }
  return { play, stop }
}
