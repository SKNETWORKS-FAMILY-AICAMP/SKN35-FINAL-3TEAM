// 대화 메시지 한 건과 거기 딸린 것들 (도구 실행 내역, 참고 문서, 승인 카드)
import React, { useState } from 'react';
import { Bot, Check, ChevronDown, CircleAlert, FileText, ShieldCheck, Workflow, X } from 'lucide-react';
import { CITED, DENIAL, eventSummary, marketSnapshot, savedReports, textAfterSnapshot } from '../../lib/events';
import { formatSeconds } from '../../lib/format';
import { Formatted, ReportContent } from './Formatted';
import { MarketCard } from './MarketCard';
import AgentFlow, { summarizeFlow } from './AgentFlow';

// 지나간 답의 진행 과정: 한 줄 요약, 누르면 그래프를 펼친다
export function ProgressReplay({ steps, theme }) {
  const [open, setOpen] = useState(false);
  if (!steps?.length) return null;
  return <div className="progress-replay">
    <button type="button" className="chip-button" aria-expanded={open} onClick={() => setOpen(!open)}>
      <Workflow size={14} aria-hidden="true" /><span className="progress-path">{summarizeFlow(steps)}</span>
      <ChevronDown size={14} className={open ? 'rot' : ''} aria-hidden="true" />
    </button>
    {open && <AgentFlow steps={steps} finished theme={theme} />}
  </div>;
}

export function ToolEvents({ events, denial }) {
  if (!events?.length && !denial) return null;
  const failed = (events ?? []).filter(event => !event.ok).length + (denial ? 1 : 0);
  return <details className="tool-events">
    <summary>
      <span className="tool-events-title">도구 {events?.length ?? 0}건 실행{failed ? ` · 문제 ${failed}건` : ''}</span>
      <span className="tool-events-chips">
        {events?.map(event => <span key={event.call_id} className={'tool-chip ' + (event.ok ? 'ok' : 'fail')}>
          {event.ok ? <Check size={12} aria-hidden="true" /> : <X size={12} aria-hidden="true" />}<strong>{event.display_name}</strong>
          <span>{eventSummary(event, denial)}</span>
        </span>)}
        {denial && <span className="tool-chip fail"><CircleAlert size={12} aria-hidden="true" />{DENIAL[denial.kind] ?? denial.kind} · {denial.display_name}</span>}
      </span>
      <span className="tool-events-more">자세히<ChevronDown size={13} aria-hidden="true" /></span>
    </summary>
    <div className="tool-events-raw">{events?.map(event => <div key={event.call_id}>
      <p><strong>{event.display_name}</strong> <code>{event.tool_name}</code></p>
      <pre>{JSON.stringify(event.arguments, null, 2)}{'\n→ '}{event.result}</pre>
    </div>)}</div>
  </details>;
}

// 문서를 검색했거나 "근거:"를 달았는데 원문을 하나도 열지 않았으면 지어낸 내용일 수 있다고 알린다
export function Sources({ items = [], searched = false, cited = false }) {
  const unread = (searched || cited) && !items.some(item => item.opened || item.previewed);
  if (!items.length && !unread) return null;
  return <div className="sources">
    {unread && <p className="notice warn"><CircleAlert size={15} aria-hidden="true" /><span>{items.length
      ? '문서 원문을 확인하지 않고 만든 답입니다. 내용이 실제 규정과 다를 수 있으니 원문을 확인해 주세요.'
      : searched
        ? '관련 문서를 찾지 못했습니다. 위 내용은 사내 규정에 근거하지 않았을 수 있습니다.'
        : '근거가 적혀 있지만 실제로 확인한 문서가 없습니다. 내용과 근거를 그대로 믿지 마세요.'}</span></p>}
    {!!items.length && <>
      <p className="sources-title">참고 문서 {items.length}</p>
      <ul className="sources-list">{items.map((item, index) => <li key={index} className={item.opened ? '' : 'dim'}>
        <FileText size={14} aria-hidden="true" /><span className="source-name">{item.title}</span>
        {item.location && <span className="source-loc">{item.location}</span>}
        {item.partial && <span className="badge outline">일부 문단</span>}
        {!item.opened && !item.previewed && <span className="badge outline">검색 결과</span>}
      </li>)}</ul>
    </>}
  </div>;
}

// 답 본문: 저장한 리포트는 원문, 금리·환율 조회는 카드, 나머지는 문단
export function AgentAnswer({ message }) {
  const reports = savedReports(message.events);
  if (reports.length) return reports.map(report => <section key={report.report_id} className="saved-report">
    <ReportContent document={report.document} markdown={report.markdown} />
  </section>);
  const snapshot = marketSnapshot(message.events);
  const rest = snapshot ? textAfterSnapshot(message.content, snapshot) : null;
  if (rest !== null) return <><MarketCard snapshot={snapshot} />{rest && <Formatted text={rest} />}</>;
  return <Formatted text={message.content} />;
}

export function AttachmentChips({ files, onRemove, disabled }) {
  if (!files?.length) return null;
  return <div className="attachments">{files.map(file => <span className="attachment" key={file.file_id}>
    <FileText size={14} aria-hidden="true" /><span>{file.filename}</span>
    {onRemove && <button type="button" disabled={disabled} aria-label={file.filename + ' 첨부 제거'} onClick={() => onRemove(file.file_id)}><X size={13} /></button>}
  </span>)}</div>;
}

// 메시지 한 건. extras: 에이전트 답 아래에 붙일 것 (문서 받기·메일 보내기)
export function Message({ message, theme, extras }) {
  if (message.role === 'user') return <article className="msg user">
    <AttachmentChips files={message.attachments} />
    {message.content && <div className="msg-bubble">{message.content}</div>}
  </article>;
  if (message.role === 'error') return <article className="msg error">
    <p className="notice error"><CircleAlert size={15} aria-hidden="true" /><span>{message.content}</span></p>
  </article>;
  return <article className="msg agent">
    <span className="avatar agent msg-avatar"><Bot size={16} aria-hidden="true" /></span>
    <div className="msg-main">
      <header className="msg-head"><strong>{message.name}</strong>
        {message.seconds !== undefined && <span className="msg-time" title="질문을 보낸 뒤 답이 올 때까지 걸린 시간">{formatSeconds(message.seconds)} 걸림</span>}</header>
      <ProgressReplay steps={message.progress} theme={theme} />
      <ToolEvents events={message.events} denial={message.denial} />
      <div className="msg-body"><AgentAnswer message={message} /></div>
      {extras}
      <Sources items={message.sources} searched={message.events?.some(event => event.tool_name === 'search_doc')} cited={CITED.test(message.content ?? '')} />
    </div>
  </article>;
}

export function ApprovalCard({ item, busy, onAnswer }) {
  return <div className="approval-card" role="group" aria-label={'승인 요청: ' + item.display_name}>
    <span className="approval-icon"><ShieldCheck size={18} aria-hidden="true" /></span>
    <div className="approval-body">
      <strong>승인이 필요합니다 · {item.display_name}</strong>
      {item.reason && <p className="muted">{item.reason}</p>}
      <code>{JSON.stringify(item.arguments)}</code>
    </div>
    <div className="btn-row">
      <button type="button" className="btn btn-sm" disabled={busy} onClick={() => onAnswer(item.call_id, false)}><X size={14} />거절</button>
      <button type="button" className="btn btn-sm btn-primary" disabled={busy} onClick={() => onAnswer(item.call_id, true)}><Check size={14} />승인</button>
    </div>
  </div>;
}
