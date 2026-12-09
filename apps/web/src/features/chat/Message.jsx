// 대화 메시지 한 건과 거기 딸린 것들 (도구 실행 내역, 참고 문서, 승인 카드)
import React, { useState } from 'react';
import { BookOpen, Bot, Check, ChevronDown, ChevronRight, CircleAlert, FileText, Hourglass, Search, ShieldCheck, Workflow, X } from 'lucide-react';
import { CITED, DENIAL, NO_EVIDENCE, eventSummary, locationParts, marketSnapshot, queryTerms, savedReports, textAfterSnapshot, toolSteps, workSummary } from '../../lib/events';
import { formatSeconds } from '../../lib/format';
import { Formatted, ReportContent } from './Formatted';
import { MarketCard } from './MarketCard';
import { AnswerSourcesProvider, EvidenceList } from './Evidence';
import AgentFlow, { summarizeFlow } from './AgentFlow';

// 지나간 답의 진행 과정: 한 줄 요약, 누르면 그래프를 펼친다 (도구를 쓰지 않은 답에만)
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

// 답 위의 작업 한 줄 (예: 사내 문서 검색 · 조항 5곳 확인). 누르면 단계별 내용과 진행 그래프
export function ToolEvents({ events, denial, steps, theme }) {
  const [graph, setGraph] = useState(false);
  if (!events?.length && !denial) return null;
  const failed = (events ?? []).some(event => !event.ok) || denial;
  return <details className={'tool-events' + (failed ? ' has-problem' : '')}>
    <summary>
      {failed ? <CircleAlert size={14} aria-hidden="true" /> : <Search size={14} aria-hidden="true" />}
      <span className="tool-events-title">{workSummary(events ?? [], denial)}</span>
      <ChevronDown size={13} className="tool-events-chev" aria-hidden="true" />
    </summary>
    <div className="tool-events-panel">
      <ToolSteps events={events ?? []} denial={denial} />
      {!!steps?.length && <div className="tool-events-flow">
        <button type="button" className="link-button" aria-expanded={graph} onClick={() => setGraph(!graph)}>
          <Workflow size={13} aria-hidden="true" />{graph ? '진행 그래프 접기' : '진행 그래프 보기'}
        </button>
        {graph && <AgentFlow steps={steps} finished theme={theme} />}
      </div>}
    </div>
  </details>;
}

// '자세히': 원본 JSON 대신 단계별 한 줄 + 문서 검색이면 찾은 조항, 원문 열람이면 실제 문단 글
function ToolSteps({ events, denial }) {
  const steps = toolSteps(events);
  const query = steps.find(step => step.kind === 'search')?.query;
  return <ol className="tool-steps">{steps.map(step => <li key={step.event.call_id} className={step.event.ok ? '' : 'fail'}>
    <span className="tool-step-icon" aria-hidden="true">{stepIcon(step)}</span>
    <div className="tool-step-main">
      <p className="tool-step-line">{stepLine(step, denial)}</p>
      {step.kind === 'search' && !!step.matches.length && <ul className="tool-step-docs">
        {step.matches.map(match => <li key={match.chunk_id}>
          <span className="tool-step-doc">{match.title}</span>
          <DocPath location={match.location} />
          {match.opened && <span className="badge ok sm">원문 확인</span>}
        </li>)}
      </ul>}
      {step.kind === 'passage' && <Passage step={step} query={query} />}
    </div>
  </li>)}</ol>;
}

function stepIcon(step) {
  if (!step.event.ok) return <X size={14} />;
  if (step.kind === 'search') return <Search size={14} />;
  if (step.kind === 'passage') return <BookOpen size={14} />;
  return <Check size={14} />;
}

function stepLine(step, denial) {
  const name = step.event.display_name;
  if (!step.event.ok) return <><strong>{name}</strong> · {eventSummary(step.event, denial)}</>;
  if (step.kind === 'search') return <>사내 문서에서 <q>{step.query}</q> 검색 · {step.matches.length ? `${step.matches.length}건 찾음` : '찾지 못함'}</>;
  if (step.kind === 'passage') return <>원문을 열어 읽음 · <strong>{step.title}</strong></>;
  return <><strong>{name}</strong> · {eventSummary(step.event, denial)}</>;
}

function DocPath({ location }) {
  const parts = locationParts(location);
  if (!parts.length) return null;
  return <span className="doc-path">{parts.map((part, index) => <span key={index}>{index > 0 && <ChevronRight size={11} aria-hidden="true" />}{part}</span>)}</span>;
}

// 실제로 열어 읽은 문단. 문서 이름·조항 경로·문서 번호를 함께 보여 사내 문서에 있는 글임을 확인하게 한다
function Passage({ step, query }) {
  const [full, setFull] = useState(false);
  const long = step.text.length > 280;
  return <figure className="passage">
    <figcaption>
      <FileText size={14} aria-hidden="true" /><strong>{step.title}</strong><DocPath location={step.location} />
    </figcaption>
    <blockquote className={long && !full ? 'clamped' : ''}><Highlight text={step.text} terms={queryTerms(query)} /></blockquote>
    <footer>
      <span><ShieldCheck size={13} aria-hidden="true" />사내 문서에 등록된 원문 · 문서 {step.doc_id} · 문단 {step.chunk_id}</span>
      {long && <button type="button" className="link-button" onClick={() => setFull(!full)}>{full ? '접기' : '전체 보기'}</button>}
    </footer>
  </figure>;
}

function Highlight({ text, terms }) {
  if (!terms.length) return text;
  const pattern = new RegExp('(' + terms.map(term => term.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')).join('|') + ')', 'g');
  return text.split(pattern).map((part, index) => index % 2 ? <mark key={index}>{part}</mark> : part);
}

// 문서를 검색했거나 "근거:"를 달았는데 원문을 하나도 열지 않았으면 지어낸 내용일 수 있다고 알린다.
// 근거는 실제로 읽은 문서만 보여 준다 (검색 결과에만 나온 문서는 '자세히'에 있다)
export function Sources({ items = [], searched = false, cited = false }) {
  const unread = (searched || cited) && !items.some(item => item.opened || item.previewed);
  if (!items.length && !unread) return null;
  return <>
    {unread && <p className="notice warn"><CircleAlert size={15} aria-hidden="true" /><span>{items.length
      ? '문서 원문을 확인하지 않고 만든 답입니다. 내용이 실제 규정과 다를 수 있으니 원문을 확인해 주세요.'
      : searched
        ? '관련 문서를 찾지 못했습니다. 위 내용은 사내 규정에 근거하지 않았을 수 있습니다.'
        : '근거가 적혀 있지만 실제로 확인한 문서가 없습니다. 내용과 근거를 그대로 믿지 마세요.'}</span></p>}
    <EvidenceList items={items} />
  </>;
}

// 답 본문: 저장한 리포트는 원문, 금리·환율 조회는 카드, 나머지는 문단
export function AgentAnswer({ message }) {
  const hideCitation = (message.sources ?? []).some(source => source.opened || source.previewed);
  const reports = savedReports(message.events);
  if (reports.length) return reports.map(report => <section key={report.report_id} className="saved-report">
    <ReportContent document={report.document} markdown={report.markdown} />
  </section>);
  const snapshot = marketSnapshot(message.events);
  const rest = snapshot ? textAfterSnapshot(message.content, snapshot) : null;
  if (rest !== null) return <><MarketCard snapshot={snapshot} />{rest && <Formatted text={rest} hideCitation={hideCitation} />}</>;
  return <Formatted text={message.content} hideCitation={hideCitation} />;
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
  return <AnswerSourcesProvider sources={message.sources}><article className="msg agent">
    <span className="avatar agent msg-avatar"><Bot size={16} aria-hidden="true" /></span>
    <div className="msg-main">
      <header className="msg-head"><strong>{message.name}</strong>
        {message.seconds !== undefined && <span className="msg-time" title="질문을 보낸 뒤 답이 올 때까지 걸린 시간">{formatSeconds(message.seconds)} 걸림</span>}</header>
      {message.events?.length || message.denial
        ? <ToolEvents events={message.events} denial={message.denial} steps={message.progress} theme={theme} />
        : <ProgressReplay steps={message.progress} theme={theme} />}
      <div className="msg-body"><AgentAnswer message={message} /></div>
      {!NO_EVIDENCE.test(message.content ?? '') && <Sources items={message.sources} searched={message.events?.some(event => event.tool_name === 'search_doc')}
        cited={CITED.test(message.content ?? '')} />}
      {extras}
    </div>
  </article></AnswerSourcesProvider>;
}

// 승인할 도구 입력값: JSON 대신 "이름 값" 줄로. 긴 글은 앞부분만
function ArgList({ args }) {
  const entries = Object.entries(args ?? {});
  if (!entries.length) return null;
  const show = value => {
    const text = typeof value === 'string' ? value : Array.isArray(value) ? value.join(', ') : JSON.stringify(value);
    return text.length > 160 ? text.slice(0, 160) + '…' : text;
  };
  return <dl className="arg-list">{entries.map(([key, value]) => <div key={key}><dt>{key}</dt><dd>{show(value)}</dd></div>)}</dl>;
}

const ROLE_NAME = { lookup: '조회', maker: '작성', checker: '검증', executor: '실행' };

// 승인 카드. 결재선(routed)이면 정해진 승인자만 버튼을 본다: 요청자는 "OOO님 승인 대기", 승인자는 "OOO님 요청"
export function ApprovalCard({ item, busy, onAnswer }) {
  const waiting = item.can_answer === false;
  const context = [
    item.routed && !waiting && `${item.requester_name}님 요청`,
    item.agent_role && `${ROLE_NAME[item.agent_role] ?? item.agent_role} 역할 에이전트`,
    item.label > 1 && `읽은 문서 최고 ${item.label}등급`,
    item.sources?.length > 0 && `근거 문서 ${item.sources.length}건`,
  ].filter(Boolean);
  return <div className={'approval-card' + (waiting ? ' waiting' : '')} role="group" aria-label={'승인 요청: ' + item.display_name}>
    <span className="approval-icon">{waiting ? <Hourglass size={18} aria-hidden="true" /> : <ShieldCheck size={18} aria-hidden="true" />}</span>
    <div className="approval-body">
      <strong>{waiting ? `${item.approver_name}님 승인 대기` : '승인이 필요합니다'} · {item.display_name}</strong>
      {item.reason && <p className="muted">{item.reason}</p>}
      {context.length > 0 && <p className="approval-context">{context.join(' · ')}</p>}
      <ArgList args={item.arguments} />
      {waiting && <p className="muted">승인되면 이어서 실행됩니다. 이 화면을 떠나도 결과는 대화에 남습니다.</p>}
    </div>
    {!waiting && <div className="btn-row">
      <button type="button" className="btn btn-sm" disabled={busy} onClick={() => onAnswer(item.call_id, false)}><X size={14} />{item.routed ? '반려' : '거절'}</button>
      <button type="button" className="btn btn-sm btn-primary" disabled={busy} onClick={() => onAnswer(item.call_id, true)}><Check size={14} />승인</button>
    </div>}
  </div>;
}
