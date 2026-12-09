// 에이전트 공유 요청. 사용자: 받은 요청(승인·반려)·보낸 요청 / 관리자: 승인 대기·처리 이력.
// surface 는 요청을 보는 화면 이름 — 지금은 '공유 요청' 화면(shares) 하나 (알림함의 공유 요청은 12/09 삭제).
import React, { useCallback, useEffect, useState } from 'react';
import { ArrowRight, Check, Share2, X } from 'lucide-react';
import { api } from '../../lib/api';
import { REQUEST_STATUS, SCOPE, dateTime } from '../../lib/format';
import { Badge, EmptyState, Loading, PageHeader, Segmented, Tabs } from '../../ui';

const statusTone = { pending: 'warn', approved: 'ok', rejected: 'off' };

export function useShareRequests({ user, notify, surface = 'shares', admin = false, onDecided }) {
  const [items, setItems] = useState(null);
  const [processing, setProcessing] = useState(null);
  const load = useCallback(async () => {
    try { setItems(await api(user, admin ? '/api/admin/share-requests' : '/api/share-requests?surface=' + surface)); }
    catch (error) { notify(error.message); setItems(previous => previous ?? []); }
  }, [user, notify, surface, admin]);
  useEffect(() => { load(); }, [load]);

  async function decide(id, approve, comment) {
    setProcessing(id);
    try {
      await api(user, `/api/share-requests/${id}/${approve ? 'approve' : 'reject'}?surface=${surface}`, { method: 'POST', body: { comment } });
      notify(approve ? '승인했습니다.' : '반려했습니다.', 'ok');
    } catch (error) { notify(error.message); }
    await load();
    await onDecided?.();
    setProcessing(null);
  }
  return { items, load, decide, processing };
}

function RequestRow({ item, actions, showTime }) {
  const [comment, setComment] = useState('');
  return <li className="request-row">
    <div className="request-main">
      <div className="request-title">
        <span className="avatar agent sm"><Share2 size={14} aria-hidden="true" /></span>
        <strong>{item.agent_name}</strong>
        <Badge tone={item.requested_scope === 'company' ? 'violet' : 'primary'}>{SCOPE[item.requested_scope]}</Badge>
        <Badge tone={statusTone[item.status]} >{REQUEST_STATUS[item.status]}</Badge>
      </div>
      <p className="request-meta">
        <span>요청 {item.requester_id}</span><ArrowRight size={12} aria-hidden="true" /><span>승인자 {item.approver_id}</span>
        {item.decided_by && <span>· 처리 {item.decided_by}</span>}
        {showTime && <span>· {item.decided_at ? '처리' : '요청'} {dateTime(item.decided_at ?? item.requested_at)}</span>}
      </p>
      {item.comment && <p className="request-comment">“{item.comment}”</p>}
      {item.decision_comment && <p className="request-comment decision">처리 의견: {item.decision_comment}</p>}
    </div>
    {actions && <div className="request-actions">
      <input className="input input-sm" aria-label="처리 의견" placeholder="의견 (선택)" maxLength={1000} value={comment} onChange={event => setComment(event.target.value)} />
      {actions.reject && <button type="button" className="btn btn-sm" disabled={actions.busy} onClick={() => actions.decide(item.request_id, false, comment)}><X size={14} />반려</button>}
      {actions.approve && <button type="button" className="btn btn-sm btn-primary" disabled={actions.busy} onClick={() => actions.decide(item.request_id, true, comment)}><Check size={14} />승인</button>}
    </div>}
  </li>;
}

export function RequestList({ entries, received, state, canApprove, canReject, showTime, empty }) {
  if (!entries.length) return <EmptyState compact icon={Share2} title={empty ?? '내역이 없습니다'} />;
  return <ul className="request-list">{entries.map(item => <RequestRow key={item.request_id} item={item} showTime={showTime}
    actions={received && item.can_decide && (canApprove || canReject)
      ? { approve: canApprove, reject: canReject, decide: state.decide, busy: state.processing !== null } : null} />)}</ul>;
}

// 사용자 화면의 받은/보낸 요청 (공유 요청 화면과 알림함이 같이 쓴다)
export function UserShareTabs({ user, notify, refreshAgents, permissions, surface }) {
  const state = useShareRequests({ user, notify, surface, onDecided: refreshAgents });
  const canReceive = permissions[surface + '.received'];
  const canSend = permissions[surface + '.sent'];
  const [tab, setTab] = useState(canReceive ? 'received' : 'sent');
  if (!state.items) return <Loading />;
  const received = state.items.filter(item => item.approver_id === user);
  const sent = state.items.filter(item => item.requester_id === user);
  const tabs = [
    canReceive && { key: 'received', label: '받은 요청', count: received.filter(item => item.status === 'pending').length },
    canSend && { key: 'sent', label: '보낸 요청', count: sent.length },
  ].filter(Boolean);
  const current = tabs.some(item => item.key === tab) ? tab : tabs[0]?.key;
  return <section className="card">
    {tabs.length > 1 && <div className="card-tabs"><Tabs label="공유 요청" value={current} onChange={setTab} items={tabs} /></div>}
    <div className="card-body flush">
      {current === 'received' && <RequestList entries={received} received state={state} empty="받은 공유 요청이 없습니다"
        canApprove={permissions[surface + '.approve']} canReject={permissions[surface + '.reject']} showTime />}
      {current === 'sent' && <RequestList entries={sent} state={state} empty="보낸 공유 요청이 없습니다" showTime />}
    </div>
  </section>;
}

export function SharesPage({ user, notify, refreshAgents, permissions, description }) {
  return <div className="page">
    <PageHeader title="공유 요청" description={description} />
    <UserShareTabs user={user} notify={notify} refreshAgents={refreshAgents} permissions={permissions} surface="shares" />
  </div>;
}

export function AdminSharesPage({ user, notify, onDecided, description }) {
  const state = useShareRequests({ user, notify, admin: true, onDecided });
  const [tab, setTab] = useState('pending');
  const [filter, setFilter] = useState('');
  const items = state.items ?? [];
  const pending = items.filter(item => item.status === 'pending');
  const done = items.filter(item => item.status !== 'pending')
    .sort((a, b) => Date.parse(b.decided_at ?? b.requested_at) - Date.parse(a.decided_at ?? a.requested_at));
  const history = done.filter(item => !filter || item.status === filter);
  return <div className="page">
    <PageHeader title="공유 요청 승인" description={description} />
    {!state.items ? <Loading /> : <section className="card">
      <div className="card-tabs">
        <Tabs label="공유 요청" value={tab} onChange={setTab} items={[
          { key: 'pending', label: '승인 대기', count: pending.length }, { key: 'history', label: '처리 이력', count: done.length }]} />
        {tab === 'history' && <Segmented label="처리 결과" value={filter} onChange={setFilter} items={[
          { key: '', label: '전체' }, { key: 'approved', label: '승인' }, { key: 'rejected', label: '반려' }]} />}
      </div>
      <div className="card-body flush">
        {tab === 'pending' ? <RequestList entries={pending} received state={state} canApprove canReject showTime empty="승인을 기다리는 요청이 없습니다" />
          : <RequestList entries={history} state={state} showTime empty="처리 이력이 없습니다" />}
      </div>
    </section>}
  </div>;
}
