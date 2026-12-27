// 로고와 같은 모양의 글자를 선으로 그린다(글꼴 파일 없이). 색은 바깥 글자색, 크기는 CSS 로 정한다.
const WORDS = {
  ARGUS: { width: 645, letters: [
    [8.5, 'M0 76V24Q0 0 24 0H76Q100 0 100 24V76M0 47H100'],
    [141.5, 'M0 76V0H74Q98 0 98 22V22Q98 44 74 44H0M58 44L98 76'],
    [272.5, 'M100 0H24Q0 0 0 24V52Q0 76 24 76H100V41H56'],
    [405.5, 'M0 0V52Q0 76 24 76H76Q100 76 100 52V0'],
    [538.5, 'M98 0H20Q0 0 0 19.0Q0 38.0 20 38.0H78Q98 38.0 98 57.0Q98 76 78 76H0'],
  ] },
  AI: { width: 150, letters: [
    [8.5, 'M0 76V24Q0 0 24 0H76Q100 0 100 24V76M0 47H100'],
    [141.5, 'M0 0V76'],
  ] },
  AGENT: { width: 641, letters: [
    [8.5, 'M0 76V24Q0 0 24 0H76Q100 0 100 24V76M0 47H100'],
    [141.5, 'M100 0H24Q0 0 0 24V52Q0 76 24 76H100V41H56'],
    [274.5, 'M92 0H14Q0 0 0 14V62Q0 76 14 76H92M0 38.0H82'],
    [399.5, 'M0 76V0H14L86 76H100V0'],
    [532.5, 'M0 0H100M50 0V76'],
  ] },
  PLATFORM: { width: 1046, letters: [
    [8.5, 'M0 76V0H74Q98 0 98 22V25Q98 47 74 47H0'],
    [139.5, 'M0 0V62Q0 76 14 76H86'],
    [258.5, 'M0 76V24Q0 0 24 0H76Q100 0 100 24V76M0 47H100'],
    [391.5, 'M0 0H100M50 0V76'],
    [524.5, 'M0 76V14Q0 0 14 0H90M0 41H78'],
    [647.5, 'M24 0H80Q104 0 104 24V52Q104 76 80 76H24Q0 76 0 52V24Q0 0 24 0Z'],
    [784.5, 'M0 76V0H74Q98 0 98 22V22Q98 44 74 44H0M58 44L98 76'],
    [915.5, 'M0 76V0H8L61 50L114 0H122V76'],
  ] },
} as const

export function Wordmark({ text }: { text: keyof typeof WORDS }) {
  const { width, letters } = WORDS[text]
  return (
    <svg viewBox={`0 0 ${width} 93`} aria-hidden="true" fill="none" stroke="currentColor" strokeWidth="17" strokeLinejoin="round">
      {letters.map(([x, d]) => <path key={x} transform={`translate(${x} 8.5)`} d={d} />)}
    </svg>
  )
}
