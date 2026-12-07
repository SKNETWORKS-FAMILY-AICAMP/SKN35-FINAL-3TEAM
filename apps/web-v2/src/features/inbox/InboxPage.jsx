// 알림함: 업무 알림(만기 알림 UC-03, 고객 안내 결과 UC-05)과 공유 요청. 서버가 본인 것만 돌려준다.
// 업무 알림은 왼쪽 목록 + 오른쪽 상세.
import React, { useCallback, useEffect, useState } from 'react';
import { Bell, CalendarClock, MailCheck, RefreshCw, Share2, Trash2 } from 'lucide-react';
import { api } from '../../lib/api';
import { dateTime, relative } from '../../lib/format';
import { Badge, EmptyState, Loading, PageHeader, Spinner, Tabs } from '../../ui';
import { useConfirm } from '../../ui/feedback';
import { UserShareTabs } from '../shares/SharesPage';

const BUCKETS = ['만기 경과', '7일 이내', '8~30일'];
const BUCKET_TONE = { '만기 경과': 'off', '7일 이내': 'warn', '8~30일': '' };
const NOTICE_STATUS = { sent: ['보냄', 'ok'], failed: ['실패', 'off'], unknown: ['확인 필요', 'warn'], rejected: ['반려', 'off'], timeout: ['시간 초과', 'off'] };

function Counts({ counts }) {
  return <span className="badge-row">{BUCKETS.map(bucket =>
    <Badge key={bucket} tone={BUCKET_TONE[bucket]}>{bucket} {counts?.[bucket] ?? 0}</Badge>)}</span>;
}

function AlertDetail({ alert }) {
  const { payload } = alert;
  if (alert.kind === 'notice_result') {
    const [label, tone] = NOTICE_STATUS[payload.status] ?? [payload.status, ''];
    return <article className="alert-detail">
      <header><h2>{alert.title}</h2><p className="muted">받은 시각 {dateTime(alert.created_at)}</p></header>
      <dl className="dl">
        <dt>발송 결과</dt><dd><Badge tone={tone}>{label}</Badge></dd>
        <dt>고객</dt><dd>{payload.customer}</dd>
        <dt>대출 번호</dt><dd>{payload.loan_id}</dd>
        <dt>만기일</dt><dd>{payload.maturity_date}</dd>
        <dt>메일 제목</dt><dd>{payload.subject}</dd>
      </dl>
      {alert.summary && <p className="alert-summary">{alert.summary}</p>}
    </article>;
  }
  const first = new Set(payload.first_look ?? []);
  return <article className="alert-detail">
    <header><h2>{alert.title}</h2><p className="muted">받은 시각 {dateTime(alert.created_at)} · 기준일 {payload.as_of}</p></header>
    {alert.summary ? <p className="alert-summary">{alert.summary}</p>
      : alert.summary_dropped && <p className="muted">안내 문장에 목록에 없는 숫자가 있어 문장을 빼고 목록만 받았습니다.</p>}
    <Counts counts={payload.counts} />
    {payload.items?.length ? <div className="table-wrap"><table className="table">
      <thead><tr><th>구분</th><th>고객</th><th>상품</th><th className="num">잔액</th><th>만기일</th><th>남은 날</th><th>할 일</th></tr></thead>
      <tbody>{payload.items.map(item => <tr key={item.loan_id}>
        <td><span className="badge-row"><Badge tone={BUCKET_TONE[item.bucket]}>{item.bucket}</Badge>{first.has(item.loan_id) && <Badge tone="primary">먼저 볼 것</Badge>}</span></td>
        <td>{item.customer}<span className="cell-sub">{item.customer_type}</span></td>
        <td>{item.product}</td>
        <td className="num">{item.balance}</td>
        <td>{item.maturity_date}</td>
        <td><strong className={item.days_left < 0 ? 'text-danger' : ''}>{item.days_left < 0 ? `${-item.days_left}일 지남` : `D-${item.days_left}`}</strong></td>
        <td>{item.follow_up}</td>
      </tr>)}</tbody>
    </table></div> : <p className="muted">기간 안에 만기가 오는 대출이 없습니다.</p>}
  </article>;
}

function Alerts({ user, notify, onChange, canDelete }) {
  const confirm = useConfirm();
  const [items, setItems] = useState(null);
  const [selected, setSelected] = useState(null);
  const [opening, setOpening] = useState(null);

  const load = useCallback(async () => {
    try {
      const list = await api(user, '/api/inbox');
      setItems(list);
      onChange?.(list.filter(item => !item.read_at).length);
    } catch (error) { notify(error.message); setItems(previous => previous ?? []); }
  }, [user, notify, onChange]);
  useEffect(() => { load(); setSelected(null); }, [load]);

  async function open(id) {
    setOpening(id);
    try { setSelected(await api(user, '/api/inbox/' + id)); await load(); } catch (error) { notify(error.message); } finally { setOpening(null); }
  }
  async function remove(item) {
    if (!await confirm({ title: '알림 지우기', body: `"${item.title}" 알림을 지울까요?`, confirmLabel: '지우기', danger: true })) return;
    try {
      await api(user, '/api/inbox/' + item.alert_id, { method: 'DELETE' });
      if (selected?.alert_id === item.alert_id) setSelected(null);
      await load();
      notify('알림을 지웠습니다.', 'ok');
    } catch (error) { notify(error.message); }
  }

  if (!items) return <Loading />;
  return <div className="split-view card">
    <div className="split-list">
      <div className="split-list-head"><span>알림 {items.length}개 · 안 읽음 {items.filter(item => !item.read_at).length}</span>
        <button type="button" className="btn btn-icon btn-ghost btn-sm" onClick={load} aria-label="새로고침" title="새로고침"><RefreshCw size={15} /></button></div>
      {items.length ? <ul className="alert-list">{items.map(item => {
        const Icon = item.kind === 'notice_result' ? MailCheck : CalendarClock;
        return <li key={item.alert_id} className={'alert-row' + (selected?.alert_id === item.alert_id ? ' selected' : '') + (item.read_at ? '' : ' unread')}>
          <button type="button" className="alert-open" onClick={() => open(item.alert_id)} aria-current={selected?.alert_id === item.alert_id ? 'true' : undefined}>
            <span className="alert-icon"><Icon size={16} aria-hidden="true" /></span>
            <span className="alert-text"><strong>{item.title}</strong>
              <small>{relative(Date.parse(item.created_at))}</small>
              {item.kind === 'maturity_alert' && <Counts counts={item.counts} />}</span>
            {opening === item.alert_id && <Spinner size={14} />}
          </button>
          {canDelete && <button type="button" className="btn btn-icon btn-ghost btn-sm alert-delete" onClick={() => remove(item)}
            aria-label={`알림 지우기: ${item.title}`} title="알림 지우기"><Trash2 size={14} /></button>}
        </li>;
      })}</ul> : <EmptyState compact icon={Bell} title="받은 알림이 없습니다" description='채팅에서 "대출 만기 알림" 에이전트에게 요청해 보세요.' />}
    </div>
    <div className="split-detail">
      {selected ? <AlertDetail alert={selected} /> : <EmptyState icon={Bell} title="알림을 선택하세요" description="왼쪽 목록에서 알림을 누르면 내용이 여기에 보입니다." />}
    </div>
  </div>;
}

export function InboxPage({ user, notify, setUnread, permissions, refreshAgents, description }) {
  const canAlerts = permissions['inbox.alerts'];
  const canShares = permissions['inbox.sent'] || permissions['inbox.received'];
  const [tab, setTab] = useState(canAlerts ? 'alerts' : 'shares');
  const current = (tab === 'alerts' && canAlerts) || !canShares ? 'alerts' : 'shares';
  return <div className="page wide">
    <PageHeader title="알림함" description={description} />
    {canAlerts && canShares && <Tabs label="알림 종류" value={current} onChange={setTab} items={[
      { key: 'alerts', label: '업무 알림', icon: Bell }, { key: 'shares', label: '공유 요청', icon: Share2 }]} />}
    {current === 'alerts' && canAlerts && <Alerts user={user} notify={notify} onChange={setUnread} canDelete={permissions['inbox.delete']} />}
    {current === 'shares' && canShares && <UserShareTabs user={user} notify={notify} refreshAgents={refreshAgents} permissions={permissions} surface="inbox" />}
    {!canAlerts && !canShares && <div className="card"><EmptyState title="볼 수 있는 알림이 없습니다" /></div>}
  </div>;
}
