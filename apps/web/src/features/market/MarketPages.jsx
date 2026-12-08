// 금리·환율 (UC-02). 관리자 쪽이 평일 아침 한국은행 ECOS 에서 받아 시장 DB 에 넣은 값을
// 직원은 기간별로 조회하고(MarketPage), 관리자는 수집 기록·급변 보류 값을 확인한다(AdminMarketPage).
import React, { useCallback, useEffect, useMemo, useState } from 'react';
import { Check, Download, Landmark, Play, RefreshCw, Search, Trash2, TrendingUp } from 'lucide-react';
import { api } from '../../lib/api';
import { dateTime } from '../../lib/format';
import { Badge, DataTable, EmptyState, ErrorState, Loading, PageHeader, Segmented, Spinner } from '../../ui';
import { useConfirm } from '../../ui/feedback';

const SERIES_NAME = { USD: '미국 달러', JPY: '일본 엔', EUR: '유로', CNY: '중국 위안', 기준금리: '한국은행 기준금리' };
const value2 = value => value === null || value === undefined ? '—'
  : Number(value).toLocaleString('ko-KR', { minimumFractionDigits: 2, maximumFractionDigits: 2 });
const isoDay = day => new Date(day.getTime() - day.getTimezoneOffset() * 60000).toISOString().slice(0, 10);
function daysAgo(days) { const day = new Date(); day.setDate(day.getDate() - days); return isoDay(day); }

// 값 하나의 변화: 기간 첫 값 대비, 바로 전 값 대비
function change(rows) {
  if (!rows.length) return null;
  const last = rows[rows.length - 1].value;
  const prev = rows.length > 1 ? rows[rows.length - 2].value : null;
  return { last, date: rows[rows.length - 1].date, diff: prev === null ? null : last - prev };
}

function diffText(diff, unit) {
  if (diff === null) return '전 값 없음';
  if (Math.abs(diff) < 0.005) return '전 값과 같음';
  const sign = diff > 0 ? '▲' : '▼';
  return `${sign} ${value2(Math.abs(diff))}${unit === '연 %' ? '%p' : '원'} (전 값 대비)`;
}

// 외부 차트 라이브러리 없이 SVG 선 하나 (값이 1개면 점)
function TrendChart({ series }) {
  const rows = series.rows;
  if (!rows.length) return <EmptyState compact title="이 기간에 값이 없습니다" />;
  const width = 760, height = 220, padX = 56, padY = 20;
  const values = rows.map(row => row.value);
  let min = Math.min(...values), max = Math.max(...values);
  if (max - min < 1e-9) { min -= 1; max += 1; }
  const x = index => rows.length === 1 ? width / 2 : padX + index * (width - padX - 12) / (rows.length - 1);
  const y = value => padY + (max - value) * (height - padY * 2) / (max - min);
  const points = rows.map((row, index) => `${x(index).toFixed(1)},${y(row.value).toFixed(1)}`).join(' ');
  const ticks = [max, (max + min) / 2, min];
  const labels = rows.length > 1 ? [0, Math.floor((rows.length - 1) / 2), rows.length - 1] : [0];
  return <svg className="market-chart" viewBox={`0 0 ${width} ${height + 24}`} role="img"
    aria-label={`${series.name} ${rows[0].date}부터 ${rows[rows.length - 1].date}까지 추이`}>
    {ticks.map(tick => <g key={tick}>
      <line x1={padX} x2={width - 8} y1={y(tick)} y2={y(tick)} className="grid" />
      <text x={padX - 8} y={y(tick) + 4} textAnchor="end" className="axis">{value2(tick)}</text>
    </g>)}
    {labels.map(index => <text key={index} x={x(index)} y={height + 16} textAnchor="middle" className="axis">{rows[index].date.slice(5)}</text>)}
    {rows.length > 1 && <polyline points={points} className="line" />}
    {rows.length <= 40 && rows.map((row, index) => <circle key={row.date} cx={x(index)} cy={y(row.value)} r="3" className="dot">
      <title>{`${row.date} ${value2(row.value)} ${series.unit}`}</title></circle>)}
  </svg>;
}

function csv(data) {
  const dates = [...new Set(data.series.flatMap(s => s.rows.map(r => r.date)))].sort();
  const byCode = Object.fromEntries(data.series.map(s => [s.code, Object.fromEntries(s.rows.map(r => [r.date, r.value]))]));
  const head = ['날짜', ...data.series.map(s => `${s.name}(${s.unit})`)];
  const lines = [head, ...dates.map(day => [day, ...data.series.map(s => byCode[s.code][day] ?? '')])];
  const blob = new Blob(['﻿' + lines.map(line => line.join(',')).join('\r\n')], { type: 'text/csv;charset=utf-8' });
  const link = Object.assign(document.createElement('a'), { href: URL.createObjectURL(blob), download: `금리환율_${data.start}_${data.end}.csv` });
  link.click();
  setTimeout(() => URL.revokeObjectURL(link.href), 1000);
}

export function MarketPage({ user, description }) {
  const [draft, setDraft] = useState({ start: daysAgo(30), end: isoDay(new Date()) });
  const [query, setQuery] = useState(draft);
  const [data, setData] = useState(null);
  const [error, setError] = useState('');
  const [selected, setSelected] = useState('USD');

  const load = useCallback(async () => {
    setData(null);
    try {
      setData(await api(user, `/api/market/history?start=${query.start}&end=${query.end}`)); setError('');
    } catch (problem) { setError(problem.message); }
  }, [user, query]);
  useEffect(() => { load(); }, [load]);

  const chosen = data?.series.find(s => s.code === selected) ?? data?.series[0];
  const tableRows = useMemo(() => {
    if (!data) return [];
    const dates = [...new Set(data.series.flatMap(s => s.rows.map(r => r.date)))].sort().reverse();
    const byCode = Object.fromEntries(data.series.map(s => [s.code, Object.fromEntries(s.rows.map(r => [r.date, r.value]))]));
    return dates.map(day => <tr key={day}><td>{day}</td>
      {data.series.map(s => <td key={s.code} className="num">{value2(byCode[s.code][day])}</td>)}</tr>);
  }, [data]);
  const preset = days => { const next = { start: daysAgo(days), end: isoDay(new Date()) }; setDraft(next); setQuery(next); };

  return <div className="page wide">
    <PageHeader title="금리·환율" description={description}
      actions={<>
        <button type="button" className="btn" onClick={load}><RefreshCw size={15} />새로고침</button>
        <button type="button" className="btn" disabled={!data || !tableRows.length} onClick={() => csv(data)}><Download size={15} />CSV 받기</button>
      </>} />
    <form className="filter-card card market-filter" onSubmit={event => { event.preventDefault(); setQuery(draft); }}>
      <label className="field"><span className="field-label">시작일</span>
        <input type="date" value={draft.start} max={draft.end} onChange={e => setDraft({ ...draft, start: e.target.value })} /></label>
      <label className="field"><span className="field-label">종료일</span>
        <input type="date" value={draft.end} min={draft.start} onChange={e => setDraft({ ...draft, end: e.target.value })} /></label>
      <div className="field"><span className="field-label">빠른 선택</span>
        <Segmented label="기간" value="" onChange={key => preset(Number(key))}
          items={[{ key: '7', label: '1주' }, { key: '30', label: '1개월' }, { key: '90', label: '3개월' }, { key: '365', label: '1년' }]} /></div>
      <div className="filter-actions"><button className="btn btn-primary"><Search size={15} />조회</button></div>
    </form>
    {error ? <ErrorState message={error} onRetry={load} /> : !data ? <Loading /> : <>
      <p className="notice info"><Landmark size={15} aria-hidden="true" />
        <span>관리자 쪽이 평일 아침 {data.source ?? '한국은행 ECOS'}에서 받아 사내 시장 DB에 넣은 값입니다. 급변으로 보류된 값은 관리자가 확인한 뒤에만 보입니다.
          채팅에서 "오늘 금리·환율 리포트 만들어줘"라고 하면 이 값으로 리포트를 만들어 내 문서에 저장합니다.</span></p>
      {data.notes?.map(note => <p key={note} className="notice">{note}</p>)}
      <div className="stat-grid market-stats">
        {data.series.map(s => {
          const now = change(s.rows);
          return <button type="button" key={s.code} className={'stat market-stat' + (chosen?.code === s.code ? ' selected' : '')}
            aria-pressed={chosen?.code === s.code} onClick={() => setSelected(s.code)}>
            <span className="stat-label">{SERIES_NAME[s.code] ?? s.name} <small>{s.unit}</small></span>
            <strong className="stat-value">{now ? value2(now.last) : '—'}</strong>
            <span className="stat-detail">{now ? `${now.date} · ${diffText(now.diff, s.unit)}` : '이 기간에 값 없음'}</span>
          </button>;
        })}
      </div>
      {chosen && <section className="card market-chart-card">
        <div className="card-header"><h2><TrendingUp size={16} aria-hidden="true" /> {chosen.name} 추이</h2>
          <p>{data.start} ~ {data.end} · {chosen.unit} · 값 {chosen.rows.length}개</p></div>
        <div className="market-chart-wrap"><TrendChart series={chosen} /></div>
      </section>}
      <DataTable label="날짜별 금리·환율" empty="이 기간에 수집된 값이 없습니다. 관리자에게 수집 상태를 문의해 주세요."
        columns={[{ key: 'date', title: '날짜', width: 120 },
          ...data.series.map(s => ({ key: s.code, title: `${SERIES_NAME[s.code] ?? s.name} (${s.unit})`, align: 'right' }))]}
        rows={tableRows} />
    </>}
  </div>;
}

const FETCH_STATUS = { loaded: ['완료', 'ok'], error: ['오류', 'off'] };
// 끝나지 않은 수집: 10분 안이면 진행 중, 그보다 오래면 중간에 끊긴 것 (서버 재시작 등)
const fetchStatus = row => FETCH_STATUS[row.status]
  ?? (Date.now() - new Date(row.fetched_at).getTime() < 10 * 60 * 1000 ? ['진행 중', 'warn'] : ['중단됨', 'off']);

function fetchSummary(detail) {
  const parts = Object.entries(detail ?? {}).map(([code, c]) => {
    if (c.status === 'error') return `${code} 오류`;
    const bits = [c.accepted && `새 값 ${c.accepted}`, c.corrected && `정정 ${c.corrected}`, c.held && `보류 ${c.held}`].filter(Boolean);
    return `${code} ${bits.length ? bits.join('·') : c.status === 'empty' ? '값 없음' : '변화 없음'}`;
  });
  return parts.join(' / ') || '—';
}

export function AdminMarketPage({ user, notify, description }) {
  const confirm = useConfirm();
  const [fetches, setFetches] = useState(null);
  const [held, setHeld] = useState(null);
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(null);

  const load = useCallback(async () => {
    try {
      const [f, h] = await Promise.all([api(user, '/api/admin/market/fetches?limit=30'), api(user, '/api/admin/market/held')]);
      setFetches(f.fetches); setHeld(h.held); setError('');
    } catch (problem) { setError(problem.message); }
  }, [user]);
  useEffect(() => { load(); }, [load]);

  async function collect() {
    if (!await confirm({ title: '지금 수집', body: '한국은행 ECOS에서 최근 10일 값을 받아 시장 DB에 넣습니다.\n같은 값은 그대로 두고, 급변 값은 보류합니다.', confirmLabel: '수집' })) return;
    setBusy('collect');
    try {
      const run = await api(user, '/api/admin/schedules/market_collect/run', { method: 'POST' });
      const problem = run.result?.error ?? run.result?.skipped;
      notify(problem ? `수집하지 못했습니다: ${problem}` : '수집을 마쳤습니다.', problem ? undefined : 'ok');
    } catch (problem) { notify(problem.message); }
    finally { setBusy(null); load(); }
  }

  async function review(row, action) {
    const approve = action === 'approve';
    const body = approve
      ? `${row.obs_date} ${row.series_code} 값 ${value2(row.value)}을(를) 씁니다.\n그날 쓰던 값(${value2(row.current)})은 정정 기록으로 남습니다.`
      : `${row.obs_date} ${row.series_code} 값 ${value2(row.value)}을(를) 쓰지 않습니다.\n기록은 남습니다.`;
    if (!await confirm({ title: approve ? '보류 값 승인' : '보류 값 버리기', body, confirmLabel: approve ? '승인' : '버리기', danger: !approve })) return;
    setBusy(row.id);
    try { await api(user, `/api/admin/market/held/${row.id}`, { method: 'POST', body: { action } }); notify(approve ? '승인했습니다.' : '버렸습니다.', 'ok'); }
    catch (problem) { notify(problem.message); }
    finally { setBusy(null); load(); }
  }

  return <div className="page wide">
    <PageHeader title="시장 데이터" description={description}
      actions={<>
        <button type="button" className="btn" onClick={load}><RefreshCw size={15} />새로고침</button>
        <button type="button" className="btn btn-primary" disabled={busy !== null} onClick={collect}>
          {busy === 'collect' ? <Spinner size={14} /> : <Play size={14} />}지금 수집</button>
      </>} />
    {error ? <ErrorState message={error} onRetry={load} /> : !fetches ? <Loading /> : <>
      <p className="notice"><Landmark size={15} aria-hidden="true" />
        <span>평일 09:10에 예약 작업이 자동으로 수집합니다(서버가 늦게 켜지면 켜질 때 한 번). 직전 값보다 크게 변한 값은 바로 쓰지 않고 아래에 보류됩니다.
          직원은 '금리·환율' 화면과 채팅 리포트에서 확인된 값만 봅니다.</span></p>
      <section className="card">
        <div className="card-header"><h2>급변 보류 값 {held.length ? <Badge tone="warn">{held.length}</Badge> : null}</h2>
          <p>승인하면 그 값을 쓰고, 버리면 쓰지 않습니다. 둘 다 기록이 남습니다.</p></div>
        <DataTable label="급변 보류 값" empty="확인할 보류 값이 없습니다."
          columns={[{ key: 'date', title: '날짜', width: 120 }, { key: 'code', title: '항목', width: 90 },
            { key: 'value', title: '보류 값', align: 'right' }, { key: 'current', title: '그날 쓰는 값', align: 'right' },
            { key: 'previous', title: '직전 값', align: 'right' }, { key: 'note', title: '사유' }, { key: 'act', title: '', width: 190 }]}
          rows={held.map(row => <tr key={row.id}>
            <td>{row.obs_date}</td><td>{row.series_code}</td>
            <td className="num"><strong>{value2(row.value)}</strong></td><td className="num">{value2(row.current)}</td>
            <td className="num">{value2(row.previous)}</td><td className="muted">{row.note}</td>
            <td><div className="row-actions">
              <button type="button" className="btn btn-sm" disabled={busy !== null} onClick={() => review(row, 'approve')}>
                {busy === row.id ? <Spinner size={14} /> : <Check size={14} />}승인</button>
              <button type="button" className="btn btn-sm" disabled={busy !== null} onClick={() => review(row, 'discard')}><Trash2 size={14} />버리기</button>
            </div></td>
          </tr>)} />
      </section>
      <section className="card">
        <div className="card-header"><h2>최근 수집 기록</h2><p>최근 30건</p></div>
        <DataTable label="최근 수집 기록" empty="아직 수집 기록이 없습니다. '지금 수집'으로 시작할 수 있습니다."
          columns={[{ key: 'at', title: '수집 시각', width: 170 }, { key: 'range', title: '요청 기간', width: 200 },
            { key: 'status', title: '결과', width: 90 }, { key: 'detail', title: '내용' }]}
          rows={fetches.map(row => {
            const [label, tone] = fetchStatus(row);
            return <tr key={row.id}>
              <td>{dateTime(row.fetched_at)}</td><td>{row.requested_start} ~ {row.requested_end}</td>
              <td><Badge tone={tone}>{label}</Badge></td>
              <td className="muted">{row.error ? `오류: ${row.error}` : fetchSummary(row.detail)}</td>
            </tr>;
          })} />
      </section>
    </>}
  </div>;
}
