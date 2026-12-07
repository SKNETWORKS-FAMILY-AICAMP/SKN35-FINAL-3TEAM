import React, { useEffect, useState } from 'react';
import { Activity, Bot, MessageSquare, ShieldCheck, Trophy, UserCheck, UsersRound } from 'lucide-react';
import { t, tf } from './i18n';

const formatNumber = new Intl.NumberFormat('ko-KR').format;

function Metric({ icon: Icon, color, label, value, detail }) {
  return <article className="panel admin-metric" style={{ '--item-accent': color }}>
    <div className="admin-metric-label">
      <span className="admin-home-icon"><Icon size={19} aria-hidden="true" /></span>
      <h3>{label}</h3>
    </div>
    <strong title={value}>{value}</strong>
    <p>{detail}</p>
  </article>;
}

function UsageChart({ days, total }) {
  const peak = Math.max(1, ...days.map(day => day.runs));
  const shortDate = day => day.slice(5).replace('-', '.');
  return <article className="panel admin-usage">
    <div className="admin-usage-heading">
      <h3><Activity size={19} aria-hidden="true" /> {t('일별 채팅 사용량')}</h3>
      <span>{tf('일평균 {n}회', { n: formatNumber(Math.round(total / days.length * 10) / 10) })}</span>
    </div>
    <div className="admin-usage-chart" role="list" aria-label={t('날짜별 채팅 실행 수')}>
      {days.map(({ day, runs }) => <div key={day} className="admin-usage-column" role="listitem" tabIndex={0}
        aria-label={tf('{day} 채팅 {n}회', { day, n: formatNumber(runs) })}>
        <span className="admin-usage-bar" style={{ '--bar-size': `${runs / peak * 100}%` }} data-empty={runs === 0} />
        <span className="admin-usage-tooltip" aria-hidden="true">{shortDate(day)} · <strong>{tf('{n}회', { n: formatNumber(runs) })}</strong></span>
      </div>)}
    </div>
    <div className="admin-usage-dates" aria-hidden="true">
      <span>{shortDate(days[0].day)}</span>
      <span>{shortDate(days[14].day)}</span>
      <span>{shortDate(days.at(-1).day)}</span>
    </div>
  </article>;
}

export function AdminDashboard({ loadSummary }) {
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
  return <section className="admin-dashboard" aria-labelledby="admin-dashboard-title">
    <div className="admin-dashboard-heading">
      <h2 id="admin-dashboard-title">{t('운영 현황')}</h2>
      <span>{t('사용 통계 · 최근 30일 (한국 시간)')}</span>
    </div>
    {error ? <div className="panel admin-dashboard-state" role="alert">
      <p>{error} {t('운영 현황을 불러오지 못했습니다.')}</p>
      <button type="button" onClick={() => setRetry(value => value + 1)}>{t('다시 불러오기')}</button>
    </div> : !data ? <p className="panel admin-dashboard-state" role="status">{t('운영 현황을 불러오는 중입니다.')}</p> : <>
      <div className="admin-metrics">
        <Metric icon={UsersRound} color="#78aaff" label={t('전체 회원')} value={tf('{n}명', { n: formatNumber(data.member_count) })}
          detail={t('DB에 등록된 전체 계정')} />
        <Metric icon={UserCheck} color="#a8c7fa" label={t('채팅 이용 구성원')} value={tf('{n}명', { n: formatNumber(data.active_members) })}
          detail={t('최근 30일 동안 채팅을 한 번 이상 이용')} />
        <Metric icon={MessageSquare} color="#74d5e4" label={t('채팅 실행')} value={tf('{n}회', { n: formatNumber(data.chat_runs) })}
          detail={t('최근 30일 채팅 요청 기준')} />
        <Metric icon={Bot} color="#65ddb0" label={t('가장 많이 사용한 에이전트')} value={data.top_agent?.name ?? '—'}
          detail={data.top_agent
            ? tf('채팅 {n}회 · 만든 사람 {creator}', { n: formatNumber(data.top_agent.runs), creator: data.top_agent.creator_name ?? '—' })
            : t('집계할 에이전트 사용 기록이 없습니다.')} />
        <Metric icon={Trophy} color="#f6b273" label={t('채팅을 가장 많이 한 구성원')} value={data.top_member?.name ?? '—'}
          detail={data.top_member ? tf('채팅 {n}회', { n: formatNumber(data.top_member.runs) }) : t('집계할 구성원 활동이 없습니다.')} />
        <Metric icon={ShieldCheck} color="#ba97ff" label={t('최근 승인 건수')} value={tf('{n}건', { n: formatNumber(data.approved_shares) })}
          detail={t('최근 30일 에이전트 공유 요청 승인')} />
      </div>
      <UsageChart days={data.daily} total={data.chat_runs} />
    </>}
  </section>;
}
