// 운영 현황: 최근 30일 사용 통계 타일 + 일별 채팅 사용량 막대 + 관리 메뉴 바로가기
import React, { useEffect, useState } from 'react';
import { Activity, Bot, ChevronRight, MessageSquare, ShieldCheck, Table2, Trophy, UserCheck, UsersRound } from 'lucide-react';
import { number } from '../../lib/format';
import { ErrorState, Loading, PageHeader, Stat } from '../../ui';

const shortDate = day => day.slice(5).replace('-', '.');

// 눈금: 0 · 중간 · 위. 중간 눈금이 1·2·5 × 10ⁿ 이 되도록 올려서 소수점 눈금이 나오지 않게 한다
function niceMax(value) {
  if (value <= 4) return 4;
  const half = value / 2;
  const power = 10 ** Math.floor(Math.log10(half));
  return [1, 2, 5, 10].find(step => step * power >= half) * power * 2;
}

function UsageChart({ days, total }) {
  const [hover, setHover] = useState(null);
  const [showTable, setShowTable] = useState(false);
  const top = niceMax(Math.max(...days.map(day => day.runs)));
  const peak = days.reduce((best, day) => day.runs > best.runs ? day : best, days[0]);
  const ticks = [top, top / 2, 0];
  return <section className="card chart-card" aria-labelledby="usage-title">
    <div className="card-header">
      <div><h2 id="usage-title"><Activity size={16} aria-hidden="true" /> 일별 채팅 사용량</h2>
        <p>최근 {days.length}일 · 일평균 {number(Math.round(total / days.length * 10) / 10)}회 · 가장 많은 날 {shortDate(peak.day)} {number(peak.runs)}회</p></div>
      <button type="button" className="btn btn-sm btn-ghost" aria-pressed={showTable} onClick={() => setShowTable(value => !value)}>
        <Table2 size={14} />{showTable ? '막대로 보기' : '표로 보기'}</button>
    </div>
    {showTable ? <div className="card-body"><div className="table-wrap chart-table"><table className="table">
      <thead><tr><th scope="col">날짜</th><th scope="col" className="num">채팅 실행</th></tr></thead>
      <tbody>{days.map(day => <tr key={day.day}><td>{day.day}</td><td className="num">{number(day.runs)}회</td></tr>)}</tbody>
    </table></div></div> : <div className="card-body">
      <div className="bar-chart">
        <div className="bar-axis" aria-hidden="true">{ticks.map(tick => <span key={tick}>{number(tick)}</span>)}</div>
        <div className="bar-plot">
          <div className="bar-grid" aria-hidden="true">{ticks.map(tick => <span key={tick} />)}</div>
          <div className="bar-columns" role="list" aria-label="날짜별 채팅 실행 수">
            {days.map((day, index) => <div key={day.day} className={'bar-slot' + (hover === index ? ' hover' : '')} role="listitem" tabIndex={0}
              aria-label={`${day.day} 채팅 ${number(day.runs)}회`}
              onMouseEnter={() => setHover(index)} onMouseLeave={() => setHover(null)} onFocus={() => setHover(index)} onBlur={() => setHover(null)}>
              <span className="bar" style={{ height: `${day.runs / top * 100}%` }} data-empty={day.runs === 0} />
              {day === peak && day.runs > 0 && hover === null && <span className="bar-label" style={{ bottom: `${day.runs / top * 100}%` }}>{number(day.runs)}</span>}
              {hover === index && <span className="bar-tip" role="tooltip"><small>{day.day}</small><strong>{number(day.runs)}회</strong></span>}
            </div>)}
          </div>
        </div>
      </div>
      <div className="bar-dates" aria-hidden="true">
        <span>{shortDate(days[0].day)}</span><span>{shortDate(days[Math.floor(days.length / 2)].day)}</span><span>{shortDate(days.at(-1).day)}</span>
      </div>
    </div>}
  </section>;
}

export function AdminHome({ loadSummary, shortcuts, description }) {
  const [retry, setRetry] = useState(0);
  const [state, setState] = useState({ data: null, error: null });

  useEffect(() => {
    const controller = new AbortController();
    setState({ data: null, error: null });
    loadSummary(controller.signal).then(data => {
      if (!controller.signal.aborted) setState({ data, error: null });
    }).catch(error => {
      if (!controller.signal.aborted) setState({ data: null, error: error.message });
    });
    return () => controller.abort();
  }, [loadSummary, retry]);

  const { data, error } = state;
  return <div className="page wide">
    <PageHeader title="운영 현황" description={description} actions={<span className="badge outline">최근 30일 · 한국 시간</span>} />
    {error ? <ErrorState message={`${error} 운영 현황을 불러오지 못했습니다.`} onRetry={() => setRetry(value => value + 1)} />
      : !data ? <Loading rows={4} /> : <>
        <div className="stat-grid">
          <Stat icon={UsersRound} label="전체 회원" value={`${number(data.member_count)}명`} detail="DB에 등록된 전체 계정" />
          <Stat icon={UserCheck} label="채팅 이용 구성원" value={`${number(data.active_members)}명`} detail="최근 30일 채팅을 한 번 이상 이용" tone="ok" />
          <Stat icon={MessageSquare} label="채팅 실행" value={`${number(data.chat_runs)}회`} detail="최근 30일 채팅 요청 기준" />
          <Stat icon={Bot} label="가장 많이 쓴 에이전트" value={data.top_agent?.name ?? '—'} tone="violet"
            detail={data.top_agent ? `채팅 ${number(data.top_agent.runs)}회 · 만든 사람 ${data.top_agent.creator_name ?? '—'}` : '집계할 에이전트 사용 기록이 없습니다.'} />
          <Stat icon={Trophy} label="채팅을 가장 많이 한 구성원" value={data.top_member?.name ?? '—'} tone="warn"
            detail={data.top_member ? `채팅 ${number(data.top_member.runs)}회` : '집계할 구성원 활동이 없습니다.'} />
          <Stat icon={ShieldCheck} label="공유 요청 승인" value={`${number(data.approved_shares)}건`} detail="최근 30일 에이전트 공유 요청 승인" tone="ok" />
        </div>
        {data.daily?.length > 0 && <UsageChart days={data.daily} total={data.chat_runs} />}
      </>}
    <section aria-labelledby="shortcut-title">
      <h2 id="shortcut-title" className="section-title">관리 메뉴</h2>
      <div className="shortcut-grid">{shortcuts.map(({ id, name, description: text, icon: Icon }) => <a key={id} className="shortcut" href={'#' + id}>
        <span className="option-icon sm"><Icon size={18} aria-hidden="true" /></span>
        <span className="shortcut-text"><strong>{name}</strong><small>{text}</small></span>
        <ChevronRight size={16} className="shortcut-arrow" aria-hidden="true" />
      </a>)}</div>
    </section>
  </div>;
}
