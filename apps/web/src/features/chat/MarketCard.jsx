// 금리·환율 조회(market_snapshot) 결과를 통화별 카드로. 값·단위·직전 관측일 대비 증감·실제 기준일.
// 답 본문이 조회 결과 표 그대로일 때만 카드로 바꾼다 (lib/events.js textAfterSnapshot).
import React from 'react';
import { ArrowDown, ArrowUp, CircleAlert, Landmark, Minus, TrendingUp } from 'lucide-react';

const SOURCE = '한국은행 경제통계시스템(ECOS)';
const FOOTER = '시장 기준 통계이며 개별 은행이 고시하는 고객 환율·금리와 다릅니다.';  // 시장 MCP 의 FOOTER 와 같은 문구

const fixed2 = value => value.toLocaleString('ko-KR', { minimumFractionDigits: 2, maximumFractionDigits: 2 });
const fetchedAt = iso => {
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return '';
  return new Intl.DateTimeFormat('ko-KR', { timeZone: 'Asia/Seoul', month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', hour12: false }).format(date);
};

function Change({ row }) {
  if (row.change === undefined) return <p className="fx-change flat">직전 관측값 없음</p>;
  const tone = row.change > 0 ? 'up' : row.change < 0 ? 'down' : 'flat';
  const Icon = { up: ArrowUp, down: ArrowDown, flat: Minus }[tone];
  const pct = row.change_pct === undefined ? '' : ` (${row.change_pct > 0 ? '+' : ''}${fixed2(row.change_pct)}%)`;
  return <p className={'fx-change ' + tone}>
    <Icon size={13} aria-hidden="true" /><span className="sr-only">{{ up: '상승', down: '하락', flat: '변동 없음' }[tone]}</span>
    {fixed2(Math.abs(row.change))}{pct}<span className="fx-faint">{row.prev_date} 대비</span>
  </p>;
}

function Item({ row, baseDate, rate }) {
  return <article className={'fx-item' + (row.missing ? ' missing' : '') + (rate ? ' rate' : '')}>
    <p className="fx-code">{rate ? <><Landmark size={14} aria-hidden="true" />{row.name ?? '한국은행 기준금리'}</> : <><b>{row.code}</b>{row.name}</>}</p>
    {row.missing ? <p className="fx-value">자료 없음</p> : <>
      <p className="fx-value">{fixed2(row.value)}<small>{rate ? '%' : row.unit}</small></p>
      {rate ? <p className="fx-change flat">{row.since_is_range_start ? '조회 범위 안에서 변동 없음' : `${row.observed_since}부터 같은 값`}
        {row.prev_value !== undefined && <span className="fx-faint">이전 {fixed2(row.prev_value)}%</span>}</p> : <Change row={row} />}
    </>}
    <p className="fx-date">{row.missing ? `요청 기준일 ${baseDate}` : `기준일 ${row.actual_date}`}
      {row.stale && <span className="fx-stale">요청일 자료 없음</span>}</p>
  </article>;
}

export function MarketCard({ snapshot }) {
  const time = fetchedAt(snapshot.fetched_at);
  // 카드마다 이미 보이는 "실제 기준일" 안내는 목록에서 뺀다
  const staleCodes = [...snapshot.fx, ...snapshot.rates].filter(row => row.stale).map(row => row.code + ':');
  const warnings = (snapshot.warnings ?? []).filter(text => !(staleCodes.some(code => text.startsWith(code)) && text.includes('실제 기준일')));
  return <section className="fx-card" aria-label={`금리·환율 조회 결과, 요청 기준일 ${snapshot.base_date}`}>
    <header className="fx-head">
      <span className="fx-title"><TrendingUp size={16} aria-hidden="true" />금리·환율<span className="fx-faint">요청 기준일 {snapshot.base_date}</span></span>
      <span className="fx-meta">
        {snapshot.mode === 'replay' && <span className="badge warn">기록 재생 · 실시간 아님</span>}
        {time && <span>조회 {time}</span>}
      </span>
    </header>
    <div className="fx-grid">
      {snapshot.fx.map(row => <Item key={row.code} row={row} baseDate={snapshot.base_date} />)}
      {snapshot.rates.map(row => <Item key={row.code} row={row} baseDate={snapshot.base_date} rate />)}
    </div>
    <details className="fx-notes" open={warnings.length > 0}>
      <summary><CircleAlert size={14} aria-hidden="true" />꼭 알아두세요</summary>
      <ul>
        <li>{FOOTER}</li>
        <li>출처: {SOURCE}</li>
        {warnings.map((text, index) => <li key={index}>{text}</li>)}
      </ul>
    </details>
  </section>;
}
