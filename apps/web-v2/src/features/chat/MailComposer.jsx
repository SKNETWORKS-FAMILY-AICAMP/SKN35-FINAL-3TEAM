// 답을 메일로 보내기 (send_mail 도구를 쓸 수 있을 때). 본인 Gmail 로 발송, 받는 사람은 최대 10명.
// 응답이 끊겨도 같은 내용·같은 request_id 로만 다시 물어 이중 발송을 막는다.
import React, { useEffect, useState } from 'react';
import { Mail, X } from 'lucide-react';
import { draftFromMessage } from '../../lib/mail-draft';
import { api } from '../../lib/api';
import { Spinner } from '../../ui';

export function MailComposer({ user, sessionId, text, busy, onBusyChange, onResult }) {
  const [open, setOpen] = useState(false);
  const [draft, setDraft] = useState(() => draftFromMessage(text));
  const [people, setPeople] = useState([]);
  const [selected, setSelected] = useState([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');
  const [result, setResult] = useState(null);
  const [attempt, setAttempt] = useState(null);
  const [requestId, setRequestId] = useState(() => crypto.randomUUID());

  useEffect(() => {
    if (!open) return undefined;
    let alive = true;
    setLoading(true);
    api(user, '/api/mail/recipients?session_id=' + encodeURIComponent(sessionId))
      .then(items => { if (alive) { setPeople(items); setError(''); } })
      .catch(problem => { if (alive) setError(problem.message); })
      .finally(() => { if (alive) setLoading(false); });
    return () => { alive = false; };
  }, [open, user, sessionId]);

  async function send(event) {
    event.preventDefault();
    if (busy) return;
    const body = attempt || { session_id: sessionId, request_id: requestId,
      recipient_ids: selected, subject: draft.subject.trim(), body: draft.body.trim() };
    setAttempt(body);
    setError('');
    onBusyChange(true);
    try {
      const response = await api(user, '/api/mail/send', { method: 'POST', body });
      setResult(response);
      onResult(response);
    } catch (problem) {
      setError(problem.message + (problem.status === 0 || problem.status >= 500 ? ' 같은 요청으로 결과를 확인하거나 보낸편지함을 확인해 주세요.' : ''));
      if (problem.status === 422 || problem.status === 404) { setAttempt(null); setRequestId(crypto.randomUUID()); }
    } finally { onBusyChange(false); }
  }

  if (!open) return <button type="button" className="btn btn-sm" disabled={busy} onClick={() => setOpen(true)}><Mail size={14} />메일로 보내기</button>;
  const locked = busy || !!attempt;
  return <form className="mail-compose" onSubmit={send}>
    <div className="mail-compose-head"><strong><Mail size={15} />메일 초안 확인</strong>
      <button type="button" className="btn btn-icon btn-ghost btn-sm" disabled={busy} onClick={() => setOpen(false)} aria-label="메일 초안 닫기"><X size={16} /></button></div>
    <p className="muted">본인 Gmail로 발송됩니다. 제목·본문을 확인하고 받는 직원을 선택해 주세요.</p>
    <label className="field"><span className="field-label">제목</span>
      <input required maxLength={200} value={draft.subject} disabled={locked} onChange={event => setDraft({ ...draft, subject: event.target.value })} /></label>
    <label className="field"><span className="field-label">본문</span>
      <textarea required rows={8} maxLength={20000} value={draft.body} disabled={locked} onChange={event => setDraft({ ...draft, body: event.target.value })} /></label>
    <fieldset disabled={locked} className="mail-people"><legend className="field-label">받는 사람 · 본인 제외 · 최대 10명</legend>
      {loading ? <p role="status" className="muted">직원 목록을 불러오는 중입니다…</p>
        : !people.length ? <p className="muted">선택할 Gmail 연결 직원이 없습니다.</p>
        : people.map(person => <label key={person.user_id} className="check mail-person">
          <input type="checkbox" checked={selected.includes(person.user_id)}
            disabled={!selected.includes(person.user_id) && selected.length >= 10}
            onChange={event => setSelected(old => event.target.checked ? [...old, person.user_id] : old.filter(id => id !== person.user_id))} />
          <span>{person.name} · {person.user_id}<small>{person.email}</small></span></label>)}
    </fieldset>
    {error && <p role="alert" className="notice error">{error}</p>}
    {result ? <p role="status" className="notice ok">{result.message}</p>
      : <div className="btn-row"><button className="btn btn-primary btn-sm" type="submit" disabled={busy || loading || !selected.length || !draft.subject.trim() || !draft.body.trim()}>
        {busy && <Spinner size={14} />}{busy ? '승인·발송 결과를 기다리는 중…' : attempt ? '같은 요청 결과 확인' : '선택한 직원에게 발송 요청'}</button></div>}
    {attempt && !result && <p className="muted">발송 요청 후에는 내용을 바꿀 수 없습니다. 승인 카드에서 최종 확인해 주세요.</p>}
    {result?.status === 'not_sent' && <button type="button" className="btn btn-sm" onClick={() => { setAttempt(null); setRequestId(crypto.randomUUID()); setResult(null); setError(''); }}>초안 수정 후 다시 요청</button>}
  </form>;
}
