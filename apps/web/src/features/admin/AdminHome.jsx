// 운영 현황: 기간(7·30·90일)을 골라 채팅 사용 흐름을 카드 다섯 장으로 한 화면에 보여준다
//   최근 7일 막대 · 회원 이용 도넛 · 에이전트 순위 · 일별 추이 선 · 부서별 에이전트 사용량
import React, { useEffect, useMemo, useRef, useState } from 'react';
import { Bot, ChevronRight, Crown, RefreshCw, Table2 } from 'lucide-react';
import { number } from '../../lib/format';
import { ErrorState, Loading, PageHeader, Segmented } from '../../ui';

const PERIODS = [{ key: 7, label: '7일' }, { key: 30, label: '30일' }, { key: 90, label: '90일' }];
const WEEKDAY = ['일', '월', '화', '수', '목', '금', '토'];
const SERIES = 4;  // 부서별 막대에서 이름으로 보여줄 에이전트 수 (나머지는 '기타')
const REMOVED = '삭제된 에이전트';  // 서버가 지운 에이전트를 묶는 이름: 색 자리를 받지 않고 '기타'로 들어간다

const shortDate = day => day.slice(5).replace('-', '.');
const weekday = day => WEEKDAY[new Date(day + 'T12:00:00Z').getUTCDay()];
const sum = list => list.reduce((total, item) => total + item.runs, 0);
const percent = (part, whole) => whole ? Math.round(part / whole * 100) : 0;
const oneDecimal = value => number(Math.round(value * 10) / 10);

// 눈금: 0 · 중간 · 위. 중간 눈금이 1·2·5 × 10ⁿ 이 되도록 올려서 소수점 눈금이 나오지 않게 한다
function niceMax(value) {
  if (value <= 4) return 4;
  const half = value / 2;
  const power = 10 ** Math.floor(Math.log10(half));
  return [1, 2, 5, 10].find(step => step * power >= half) * power * 2;
}

function CardHead({ title, meta, children }) {
  return <header className="dash-head">
    <div className="dash-head-text"><h2>{title}</h2>{meta && <p>{meta}</p>}</div>
    {children && <div className="dash-head-actions">{children}</div>}
  </header>;
}

function TableToggle({ on, onChange, chartLabel = '차트로 보기' }) {
  return <button type="button" className="btn btn-sm btn-ghost" aria-pressed={on} onClick={() => onChange(!on)}>
    <Table2 size={14} aria-hidden="true" />{on ? chartLabel : '표로 보기'}
  </button>;
}

// ── 1. 최근 7일 막대: 가장 많은 날만 진하게, 평균선은 점선 ──
function WeekCard({ daily }) {
  const [hover, setHover] = useState(null);
  const week = daily.slice(-7);
  const total = sum(week);
  const average = total / week.length;
  const peak = week.reduce((best, day, index) => day.runs > week[best].runs ? index : best, 0);
  const top = niceMax(Math.max(...week.map(day => day.runs)));
  return <section className="card dash-card dash-week" aria-labelledby="week-title">
    <CardHead title={<span id="week-title">채팅 실행 · 최근 7일</span>} />
    <div className="dash-figure">
      <strong className="dash-big">{number(total)}<small>회</small></strong>
      <span className="dash-pill">일평균 {oneDecimal(average)}회</span>
    </div>
    <p className="dash-note">오늘 포함 7일 · 채팅 요청 기준</p>
    <div className="week-plot">
      <div className="week-bars" role="list" aria-label="최근 7일 날짜별 채팅 실행 수">
        {week.map((day, index) => <div key={day.day} role="listitem" tabIndex={0}
          className={'week-slot' + (index === peak && day.runs > 0 ? ' peak' : '') + (hover === index ? ' hover' : '')}
          aria-label={`${day.day} ${weekday(day.day)}요일 채팅 ${number(day.runs)}회`}
          onMouseEnter={() => setHover(index)} onMouseLeave={() => setHover(null)} onFocus={() => setHover(index)} onBlur={() => setHover(null)}>
          <span className="week-bar" style={{ height: `${day.runs / top * 100}%` }} data-empty={day.runs === 0} />
          {index === peak && day.runs > 0 && hover === null && <span className="week-peak" style={{ bottom: `${day.runs / top * 100}%` }}>최고 {number(day.runs)}회</span>}
          {hover === index && <span className="chart-tip" role="tooltip"><small>{shortDate(day.day)} ({weekday(day.day)})</small><strong>{number(day.runs)}회</strong></span>}
        </div>)}
      </div>
      {total > 0 && <div className="week-average" style={{ bottom: `${average / top * 100}%` }} aria-hidden="true">
        <span>주 평균 {oneDecimal(average)}회</span>
      </div>}
    </div>
    <div className="week-days" aria-hidden="true">
      {week.map((day, index) => <span key={day.day} className={index === week.length - 1 ? 'today' : ''}>{index === week.length - 1 ? '오늘' : weekday(day.day)}</span>)}
    </div>
  </section>;
}

// ── 2. 회원 이용 도넛 ──
function MembersCard({ data, days }) {
  const total = data.member_count;
  const active = Math.min(data.active_members, total);
  const idle = Math.max(total - active, 0);
  const radius = 52;
  const length = 2 * Math.PI * radius;
  const activeLength = total ? length * active / total : 0;
  const gap = active && idle ? 3 : 0;
  return <section className="card dash-card dash-members" aria-labelledby="members-title">
    <CardHead title={<span id="members-title">전체 회원</span>} meta={`최근 ${days}일 채팅 이용 기준`} />
    <div className="donut-row">
      <div className="donut" role="img" aria-label={`전체 회원 ${total}명 중 ${active}명이 채팅을 이용했습니다.`}>
        <svg viewBox="0 0 132 132" aria-hidden="true">
          <circle cx="66" cy="66" r={radius} className="donut-track" />
          {idle > 0 && <circle cx="66" cy="66" r={radius} className="donut-idle"
            strokeDasharray={`${Math.max(length - activeLength - gap * 2, 0)} ${length}`} strokeDashoffset={-(activeLength + gap)} />}
          {active > 0 && <circle cx="66" cy="66" r={radius} className="donut-active"
            strokeDasharray={`${Math.max(activeLength - (idle ? gap : 0), 0)} ${length}`} />}
        </svg>
        <div className="donut-center"><strong>{number(total)}<small>명</small></strong><span>전체 회원</span></div>
      </div>
      <ul className="donut-legend">
        <li><span className="swatch active" aria-hidden="true" /><span>채팅 이용</span><strong>{number(active)}명</strong><small>{percent(active, total)}%</small></li>
        <li><span className="swatch idle" aria-hidden="true" /><span>아직 안 씀</span><strong>{number(idle)}명</strong><small>{percent(idle, total)}%</small></li>
      </ul>
    </div>
    <dl className="dash-facts">
      <div><dt>가장 많이 쓴 구성원</dt><dd>{data.top_member ? <>{data.top_member.name}<small>{number(data.top_member.runs)}회</small></> : '—'}</dd></div>
      <div><dt>공유 요청 승인</dt><dd>{number(data.approved_shares)}<small>건</small></dd></div>
    </dl>
  </section>;
}

// ── 3. 에이전트 순위: 1위를 따로 크게, 아래는 가로 막대 ──
function AgentsCard({ agents, total }) {
  const leader = agents[0];
  const top = niceMax(leader?.runs ?? 0);
  return <section className="card dash-card dash-agents" aria-labelledby="agents-title">
    <CardHead title={<span id="agents-title">가장 많이 사용한 에이전트</span>}>
      <a className="dash-link" href="#admin-agents">전체 보기<ChevronRight size={14} aria-hidden="true" /></a>
    </CardHead>
    {!leader ? <p className="dash-empty">이 기간에 집계할 에이전트 사용 기록이 없습니다.</p> : <>
      <div className="agent-leader">
        <span className="agent-leader-icon"><Bot size={18} aria-hidden="true" /></span>
        <div className="agent-leader-text">
          <strong title={leader.name}>{leader.name}<span className="badge primary"><Crown size={11} aria-hidden="true" />1위</span></strong>
          <small>{leader.creator_name ? `${leader.creator_name} · ` : '기본 제공 · '}전체 채팅의 {percent(leader.runs, total)}%</small>
        </div>
        <span className="agent-leader-runs">{number(leader.runs)}<small>회</small></span>
      </div>
      <ol className="rank-list" aria-label="에이전트별 채팅 실행 수">
        {agents.map((agent, index) => <li key={agent.name + index} className={index === 0 ? 'lead' : ''}>
          <span className="rank-no">{index + 1}</span>
          <span className="rank-name" title={agent.name}>{agent.name}</span>
          <span className="rank-track"><span className="rank-fill" style={{ width: `${agent.runs / top * 100}%` }} /></span>
          <span className="rank-value">{number(agent.runs)}</span>
        </li>)}
      </ol>
      <div className="rank-axis" aria-hidden="true"><span>0</span><span>{number(top / 2)}</span><span>{number(top)}회</span></div>
    </>}
  </section>;
}

// 끝이 튀지 않는 부드러운 선 (monotone cubic)
function smoothPath(points) {
  if (points.length < 2) return '';
  const n = points.length;
  const slopes = points.slice(0, -1).map((point, i) => (points[i + 1].y - point.y) / (points[i + 1].x - point.x));
  const tangents = points.map((_, i) => i === 0 ? slopes[0] : i === n - 1 ? slopes[n - 2]
    : slopes[i - 1] * slopes[i] <= 0 ? 0 : (slopes[i - 1] + slopes[i]) / 2);
  slopes.forEach((slope, i) => {
    if (slope === 0) { tangents[i] = 0; tangents[i + 1] = 0; return; }
    const a = tangents[i] / slope, b = tangents[i + 1] / slope, s = a * a + b * b;
    if (s > 9) { const t = 3 / Math.sqrt(s); tangents[i] = t * a * slope; tangents[i + 1] = t * b * slope; }
  });
  let path = `M${points[0].x},${points[0].y}`;
  for (let i = 0; i < n - 1; i += 1) {
    const dx = (points[i + 1].x - points[i].x) / 3;
    path += ` C${points[i].x + dx},${points[i].y + tangents[i] * dx} ${points[i + 1].x - dx},${points[i + 1].y - tangents[i + 1] * dx} ${points[i + 1].x},${points[i + 1].y}`;
  }
  return path;
}

// 합이 가장 큰 연속 구간
function busiestSpan(daily, width) {
  if (daily.length < width) return null;
  let best = null;
  for (let start = 0; start + width <= daily.length; start += 1) {
    const runs = sum(daily.slice(start, start + width));
    if (!best || runs > best.runs) best = { start, end: start + width - 1, runs };
  }
  return best?.runs ? best : null;
}

// ── 4. 일별 추이 선 + 집중 구간 ──
function TrendCard({ daily, total, days }) {
  const [hover, setHover] = useState(null);
  const [table, setTable] = useState(false);
  const plot = useRef(null);
  const W = 1000, H = 200;
  const top = niceMax(Math.max(...daily.map(day => day.runs)));
  const x = index => daily.length === 1 ? W / 2 : index / (daily.length - 1) * W;
  const y = runs => H - runs / top * H;
  const points = daily.map((day, index) => ({ x: x(index), y: y(day.runs) }));
  const line = smoothPath(points);
  const peak = daily.reduce((best, day, index) => day.runs > daily[best].runs ? index : best, 0);
  const span = busiestSpan(daily, days <= 7 ? 2 : days <= 30 ? 4 : 7);
  const ticks = [top, top / 2, 0];
  const pick = event => {
    const rect = plot.current.getBoundingClientRect();
    const ratio = Math.min(Math.max((event.clientX - rect.left) / rect.width, 0), 1);
    setHover(Math.round(ratio * (daily.length - 1)));
  };
  const keys = event => {
    if (event.key !== 'ArrowLeft' && event.key !== 'ArrowRight') return;
    event.preventDefault();
    setHover(current => Math.min(Math.max((current ?? daily.length - 1) + (event.key === 'ArrowRight' ? 1 : -1), 0), daily.length - 1));
  };
  const left = index => `${x(index) / W * 100}%`;
  const bottom = runs => `${runs / top * 100}%`;
  return <section className="card dash-card dash-trend" aria-labelledby="trend-title">
    <CardHead title={<span id="trend-title">일별 채팅 실행</span>} meta={`최근 ${days}일 · 총 ${number(total)}회`}>
      <TableToggle on={table} onChange={setTable} chartLabel="선으로 보기" />
    </CardHead>
    <dl className="trend-facts">
      <div className="focus"><dt>집중 구간</dt><dd>{span ? <>{shortDate(daily[span.start].day)}–{shortDate(daily[span.end].day)}<small>{number(span.runs)}회 · {percent(span.runs, total)}%</small></> : '—'}</dd></div>
      <div><dt>가장 많은 날</dt><dd>{daily[peak].runs ? <>{shortDate(daily[peak].day)}<small>{number(daily[peak].runs)}회</small></> : '—'}</dd></div>
      <div><dt>일평균</dt><dd>{oneDecimal(total / daily.length)}<small>회</small></dd></div>
    </dl>
    {table ? <div className="table-wrap chart-table"><table className="table">
      <thead><tr><th scope="col">날짜</th><th scope="col" className="num">채팅 실행</th></tr></thead>
      <tbody>{daily.map(day => <tr key={day.day}><td>{day.day} ({weekday(day.day)})</td><td className="num">{number(day.runs)}회</td></tr>)}</tbody>
    </table></div> : <>
      <div className="trend-chart">
        <div className="trend-axis" aria-hidden="true">{ticks.map(tick => <span key={tick}>{number(tick)}</span>)}</div>
        <div className="trend-plot" ref={plot} tabIndex={0} role="img"
          aria-label={`최근 ${days}일 일별 채팅 실행. 가장 많은 날 ${daily[peak].day} ${daily[peak].runs}회. 좌우 화살표로 날짜를 옮겨 볼 수 있습니다.`}
          onMouseMove={pick} onMouseLeave={() => setHover(null)} onKeyDown={keys} onBlur={() => setHover(null)}>
          <div className="trend-grid" aria-hidden="true">{ticks.map(tick => <span key={tick} />)}</div>
          {span && <div className="trend-band" style={{ left: left(span.start), width: `calc(${left(span.end)} - ${left(span.start)})` }} aria-hidden="true">
            <span>집중 구간</span>
          </div>}
          <svg viewBox={`0 0 ${W} ${H}`} preserveAspectRatio="none" aria-hidden="true">
            <defs><linearGradient id="trend-fill" x1="0" x2="0" y1="0" y2="1">
              <stop offset="0" className="trend-fill-top" /><stop offset="1" className="trend-fill-bottom" />
            </linearGradient></defs>
            <path d={`${line} L${W},${H} L0,${H} Z`} fill="url(#trend-fill)" />
            <path d={line} className="trend-line" vectorEffect="non-scaling-stroke" />
          </svg>
          {daily[peak].runs > 0 && hover === null && <>
            <span className="trend-dot peak" style={{ left: left(peak), bottom: bottom(daily[peak].runs) }} aria-hidden="true" />
            <span className="trend-label" style={{ left: left(peak), bottom: bottom(daily[peak].runs) }} aria-hidden="true">최고 {number(daily[peak].runs)}회</span>
          </>}
          {hover !== null && <>
            <span className="trend-cross" style={{ left: left(hover) }} aria-hidden="true" />
            <span className="trend-dot" style={{ left: left(hover), bottom: bottom(daily[hover].runs) }} aria-hidden="true" />
            <span className={'chart-tip trend-tip' + (hover > daily.length * .75 ? ' end' : hover < daily.length * .25 ? ' start' : '')}
              style={{ left: left(hover) }} role="tooltip">
              <small>{daily[hover].day} ({weekday(daily[hover].day)})</small><strong>{number(daily[hover].runs)}회</strong>
            </span>
          </>}
        </div>
      </div>
      <div className="trend-dates" aria-hidden="true">
        <span>{shortDate(daily[0].day)}</span><span>{shortDate(daily[Math.floor(daily.length / 2)].day)}</span><span>{shortDate(daily.at(-1).day)}</span>
      </div>
    </>}
  </section>;
}

// ── 5. 부서별 에이전트 사용량: 누적 가로 막대 ──
function DepartmentsCard({ departments, total }) {
  const [metric, setMetric] = useState('runs');
  const [table, setTable] = useState(false);
  const [hover, setHover] = useState(null);
  // 색은 순위가 아니라 에이전트를 따라간다: 전체 기간 합계로 상위 넷을 정하고 나머지는 '기타'
  const named = useMemo(() => {
    const totals = new Map();
    departments.forEach(dept => dept.agents.forEach(agent => {
      if (agent.name !== REMOVED) totals.set(agent.name, (totals.get(agent.name) ?? 0) + agent.runs);
    }));
    return [...totals].sort((a, b) => b[1] - a[1] || a[0].localeCompare(b[0], 'ko')).slice(0, SERIES).map(([name]) => name);
  }, [departments]);
  const hasOther = departments.some(dept => dept.agents.some(agent => !named.includes(agent.name)));
  const legend = [...named.map((name, index) => ({ name, slot: index + 1 })), ...(hasOther ? [{ name: '기타', slot: 'other' }] : [])];
  const widest = Math.max(...departments.map(dept => dept.runs), 1);
  const rows = departments.map(dept => {
    const byName = new Map(dept.agents.map(agent => [agent.name, agent.runs]));
    const segments = named.map((name, index) => ({ name, slot: index + 1, runs: byName.get(name) ?? 0 }));
    const other = dept.agents.filter(agent => !named.includes(agent.name)).reduce((total, agent) => total + agent.runs, 0);
    if (other) segments.push({ name: '기타', slot: 'other', runs: other });
    return { ...dept, segments: segments.filter(segment => segment.runs > 0) };
  });
  return <section className="card dash-card dash-dept" aria-labelledby="dept-title">
    <CardHead title={<span id="dept-title">부서별 에이전트 사용량</span>} meta={`부서 ${number(departments.length)}곳 · 채팅 실행 ${number(total)}회`}>
      <select className="select select-sm" value={metric} onChange={event => setMetric(event.target.value)} aria-label="막대 기준">
        <option value="runs">채팅 실행 수</option>
        <option value="share">부서 안 비율</option>
      </select>
      <TableToggle on={table} onChange={setTable} />
    </CardHead>
    {!departments.length ? <p className="dash-empty">이 기간에 집계할 부서 사용 기록이 없습니다.</p> : <>
      <ul className="dept-legend" aria-label="에이전트 색 구분">
        {legend.map(item => <li key={item.name}><span className={`swatch s-${item.slot}`} aria-hidden="true" /><span title={item.name}>{item.name}</span></li>)}
      </ul>
      {table ? <div className="table-wrap chart-table"><table className="table">
        <thead><tr><th scope="col">부서</th><th scope="col">에이전트</th><th scope="col" className="num">채팅 실행</th><th scope="col" className="num">부서 안 비율</th></tr></thead>
        <tbody>{rows.flatMap(dept => dept.segments.map((segment, index) => <tr key={dept.dept_name + segment.name}>
          <td>{index === 0 ? dept.dept_name : ''}</td><td>{segment.name}</td>
          <td className="num">{number(segment.runs)}회</td><td className="num">{percent(segment.runs, dept.runs)}%</td>
        </tr>))}</tbody>
      </table></div> : <ul className="dept-rows">
        {rows.map((dept, row) => <li key={dept.dept_name}>
          <div className="dept-name">
            <strong title={dept.dept_name}>{dept.dept_name}</strong>
            {row === 0 && rows.length > 1 && <span className="badge ok">가장 많이 씀</span>}
            <span className="dept-total">{number(dept.runs)}회<small>{percent(dept.runs, total)}%</small></span>
          </div>
          <div className="dept-track">
            <div className="dept-bar" style={{ width: metric === 'share' ? '100%' : `${dept.runs / widest * 100}%` }}>
              {dept.segments.map(segment => {
                const key = dept.dept_name + '|' + segment.name;
                return <span key={segment.name} className={`dept-seg s-${segment.slot}` + (hover?.key === key ? ' hover' : '')} tabIndex={0}
                  style={{ flexGrow: segment.runs }} aria-label={`${dept.dept_name} ${segment.name} ${segment.runs}회`}
                  onMouseEnter={() => setHover({ key, ...segment, dept: dept.dept_name, share: percent(segment.runs, dept.runs) })}
                  onMouseLeave={() => setHover(null)} onFocus={() => setHover({ key, ...segment, dept: dept.dept_name, share: percent(segment.runs, dept.runs) })}
                  onBlur={() => setHover(null)}>
                  {hover?.key === key && <span className="chart-tip" role="tooltip"><small>{hover.dept} · {hover.name}</small><strong>{number(hover.runs)}회 · {hover.share}%</strong></span>}
                </span>;
              })}
            </div>
          </div>
        </li>)}
      </ul>}
      <div className="dept-tops">
        <h3>부서별 가장 많이 쓴 에이전트</h3>
        <ul>{departments.map(dept => {
          const top = dept.agents[0];
          const slot = named.indexOf(top?.name) + 1 || 'other';
          return <li key={dept.dept_name}><span>{dept.dept_name}</span>
            <span title={top?.name}><span className={`swatch s-${slot}`} aria-hidden="true" />{top?.name ?? '—'}</span>
            <span>{top ? `${number(top.runs)}회 · ${percent(top.runs, dept.runs)}%` : ''}</span></li>;
        })}</ul>
      </div>
    </>}
  </section>;
}

export function AdminHome({ loadSummary }) {
  const [days, setDays] = useState(30);
  const [retry, setRetry] = useState(0);
  const [state, setState] = useState({ data: null, error: null, loading: true });

  useEffect(() => {
    const controller = new AbortController();
    setState(current => ({ ...current, error: null, loading: true }));
    loadSummary(controller.signal, days).then(data => {
      if (!controller.signal.aborted) setState({ data, error: null, loading: false });
    }).catch(error => {
      if (!controller.signal.aborted) setState({ data: null, error: error.message, loading: false });
    });
    return () => controller.abort();
  }, [loadSummary, days, retry]);

  const { data, error, loading } = state;
  const asOf = data?.daily?.at(-1)?.day.replaceAll('-', '.');
  return <div className="page wide dash-page">
    <PageHeader title="운영 현황"
      description={<span className="dash-asof"><span className="live-dot" aria-hidden="true" />{asOf ? `${asOf} 기준 · ` : ''}최근 {days}일 (한국 시간)</span>}
      actions={<>
        <Segmented label="집계 기간" items={PERIODS} value={days} onChange={setDays} />
        <button type="button" className="btn btn-sm" onClick={() => setRetry(value => value + 1)} disabled={loading}>
          <RefreshCw size={14} className={loading && data ? 'spin' : ''} aria-hidden="true" />다시 불러오기
        </button>
      </>} />
    {error ? <ErrorState message={`${error} 운영 현황을 불러오지 못했습니다.`} onRetry={() => setRetry(value => value + 1)} />
      : !data ? <Loading rows={4} /> : <div className={'dash-grid' + (loading ? ' is-loading' : '')} aria-busy={loading}>
        <WeekCard daily={data.daily} />
        <MembersCard data={data} days={days} />
        <AgentsCard agents={data.top_agents ?? []} total={data.chat_runs} />
        <TrendCard daily={data.daily} total={data.chat_runs} days={days} />
        <DepartmentsCard departments={data.departments ?? []} total={data.chat_runs} />
      </div>}
  </div>;
}
