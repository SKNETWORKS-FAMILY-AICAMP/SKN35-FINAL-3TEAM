// 작업 채팅: 왼쪽 대화 목록 + 오른쪽 대화. 답을 기다리는 동안 진행 그래프와 승인 요청을 보여 준다.
import React, { useCallback, useEffect, useRef, useState } from 'react';
import {
  ArrowUp, Bot, CalendarClock, ChevronRight, CircleAlert, ClipboardList, MessageSquare, Paperclip, Plus, ScrollText, SquarePen, Trash2, TrendingUp,
} from 'lucide-react';
import { api, streamChat } from '../../lib/api';
import { conversationTitle, currentConversation, recentConversations } from '../../lib/chat-history';
import { DEFAULT_AGENT, relative } from '../../lib/format';
import { NO_EVIDENCE, documentsFromEvents } from '../../lib/events';
import { EmptyState, SearchInput, Spinner } from '../../ui';
import AgentSelect from './AgentSelect';
import AgentFlow, { summarizeFlow } from './AgentFlow';
import { ApprovalCard, AttachmentChips, Message } from './Message';
import { MailComposer } from './MailComposer';
import { DocumentDownloads } from '../documents/DocumentDownloads';
import { HiddenDocsNotice } from '../agents/DocPicker';
import { DocViewerHost } from './Evidence';

// 첫 화면 추천 질문. 지금 고른 에이전트가 필요한 도구를 못 쓰면 그 카드는 숨긴다. 누르면 입력창에 채운다
const SUGGESTIONS = [
  { name: '사내 규정 묻기', description: '규정 원문을 찾아 근거와 함께 답합니다.', needs: ['search_doc'], icon: ScrollText,
    example: '당좌예금 개설할 때 필요한 서류는?' },
  { name: '오늘 금리·환율', description: '주요 통화 환율과 기준금리를 기준일과 함께 봅니다.', needs: ['market_snapshot'], icon: TrendingUp,
    example: '오늘 기준 주요 통화 환율과 기준금리 알려줘' },
  { name: '만기 다가오는 대출', description: '내 담당 대출 중 만기가 가까운 건을 찾습니다.', needs: ['loans_maturing'], icon: CalendarClock,
    example: '30일 이내 만기 대출 알려줘' },
  { name: '금리·환율 아침 리포트', description: '양식에 맞춰 리포트를 만들고 저장합니다.', needs: ['market_snapshot', 'save_morning_report'], icon: ClipboardList,
    example: '오늘 금리·환율 아침 리포트 만들어 줘' },
];
const ACCEPT = '.hwp,.hwpx,.pdf,.docx,.xlsx,.pptx,.html,.htm,.eml,.csv,.tsv,.md,.markdown,.png,.jpg,.jpeg,.tif,.tiff,.gif,.bmp';
const MAX_FILES = 5;
const MAX_BYTES = 20 * 1024 * 1024;

function Elapsed({ since }) {
  const [now, setNow] = useState(Date.now());
  useEffect(() => {
    const timer = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(timer);
  }, []);
  const seconds = Math.max(0, Math.floor((now - since) / 1000));
  return <span className="elapsed">{seconds < 60 ? `${seconds}초` : `${Math.floor(seconds / 60)}분 ${seconds % 60}초`} 지남</span>;
}

// ── 대화 목록 (왼쪽) ──
export function ConversationList({ history, agents, currentId, busy, deleting, canDelete, onOpen, onDelete, onNew }) {
  const [query, setQuery] = useState('');
  const recent = recentConversations(history);
  const agentName = thread => thread.agentId === null ? DEFAULT_AGENT.name
    : agents.find(item => item.agent_id === thread.agentId)?.name ?? '사용할 수 없는 에이전트';
  const q = query.trim().toLowerCase();
  const visible = q ? recent.filter(thread => `${conversationTitle(thread)} ${agentName(thread)}`.toLowerCase().includes(q)) : recent;
  return <aside className="convo-panel" aria-label="최근 대화">
    <div className="convo-head">
      <h2>대화</h2>
      <button type="button" className="btn btn-sm btn-soft" disabled={busy} onClick={onNew}><SquarePen size={14} />새 대화</button>
    </div>
    {recent.length > 4 && <div className="convo-search"><SearchInput value={query} onChange={setQuery} placeholder="대화 검색" /></div>}
    <div className="convo-list">
      {!recent.length && <EmptyState compact icon={MessageSquare} title="아직 대화가 없습니다" description="시작한 대화가 여기에 쌓입니다." />}
      {q && !visible.length && <p className="convo-empty">"{query.trim()}"에 맞는 대화가 없습니다.</p>}
      {visible.map(thread => {
        const title = conversationTitle(thread);
        const selected = currentId === thread.id;
        return <div key={thread.id} className={'convo-row' + (selected ? ' selected' : '')}>
          <button type="button" className="convo-open" disabled={busy || deleting === thread.id}
            aria-current={selected ? 'true' : undefined} aria-label={`대화 열기: ${title}`} title={`${title} · ${agentName(thread)}`}
            onClick={() => onOpen(thread)}>
            <strong>{title}</strong>
            <small><span>{agentName(thread)}</span>{thread.updatedAt > 0 && <span>{relative(thread.updatedAt)}</span>}</small>
          </button>
          {canDelete && <button type="button" className="convo-delete" disabled={busy || !!deleting}
            aria-label={`대화 지우기: ${title}`} title="대화 지우기" onClick={() => onDelete(thread)}>
            {deleting === thread.id ? <Spinner size={14} /> : <Trash2 size={14} />}</button>}
        </div>;
      })}
    </div>
  </aside>;
}

// 에이전트가 삭제·비활성화된 지난 대화: 기록만 보여 준다
export function ReadOnlyConversation({ thread, agentName, reason, onLeave, theme, user }) {
  return <DocViewerHost user={user}><section className="chat-main">
    <div className="chat-toolbar">
      <span className="agent-select-button static"><span className="avatar agent sm"><Bot size={15} aria-hidden="true" /></span>
        <span className="agent-select-name">{agentName}</span></span>
      <span className="spacer" />
      <button type="button" className="btn btn-sm" onClick={onLeave}><Plus size={15} />새 대화</button>
    </div>
    <div className="chat-scroll"><div className="thread">
      {thread.messages.map((message, index) => <Message key={index} message={message} theme={theme} />)}
    </div></div>
    <div className="composer-wrap"><p className="notice lock readonly-note"><CircleAlert size={15} aria-hidden="true" />
      <span>{reason} 기록만 볼 수 있고, 이어서 대화할 수는 없습니다.</span></p></div>
  </section></DocViewerHost>;
}

export function ChatPage({ user, tools, agents, activeId, setActiveId, chatHistory, changeConversation, newConversation, notify, onBusyChange, permissions, theme }) {
  const [input, setInput] = useState('');
  const [sending, setSending] = useState(false);
  const [sentAt, setSentAt] = useState(0);
  const [mailBusy, setMailBusy] = useState(false);
  const [approvals, setApprovals] = useState([]);
  const [answering, setAnswering] = useState('');
  const [progress, setProgress] = useState([]);
  const [attachments, setAttachments] = useState([]);
  const [uploading, setUploading] = useState(false);
  const fileInput = useRef(null);
  const textarea = useRef(null);
  const alive = useRef(true);
  const controller = useRef(new AbortController());
  const chatEnd = useRef(null);
  const usable = [DEFAULT_AGENT, ...agents.filter(agent => agent.status === 'active')];
  const active = usable.find(agent => agent.agent_id === activeId) ?? DEFAULT_AGENT;
  const canUseTool = name => tools.some(tool => tool.name === name) && (active.agent_id === null || active.tools?.includes(name));
  const canParse = canUseTool('parse_doc');
  const canMail = canUseTool('send_mail');
  const busy = sending || uploading || mailBusy;
  const conversation = currentConversation(chatHistory, active.agent_id);
  const suggestions = SUGGESTIONS.filter(item => item.needs.every(canUseTool));

  useEffect(() => { onBusyChange(busy); }, [busy, onBusyChange]);
  useEffect(() => () => {
    alive.current = false;
    controller.current.abort();
    onBusyChange(false);
  }, [onBusyChange]);
  useEffect(() => { chatEnd.current?.scrollIntoView({ block: 'nearest' }); }, [conversation.messages.length, sending, approvals.length, progress.length]);
  // 입력창 높이: 내용에 맞춰 늘린다 (최대 220px)
  useEffect(() => {
    const element = textarea.current;
    if (!element) return;
    element.style.height = 'auto';
    element.style.height = Math.min(220, element.scrollHeight) + 'px';
  }, [input]);

  // 답을 기다리는 동안 승인 요청(ASK)이 오는지 1초마다 확인한다
  const pollApprovals = useCallback(async () => {
    try { setApprovals(await api(user, '/api/approvals', { quiet: true })); } catch { /* 다음 차례에 다시 */ }
  }, [user]);
  useEffect(() => {
    if (!sending && !mailBusy) { setApprovals([]); return undefined; }
    const timer = setInterval(pollApprovals, 1000);
    return () => clearInterval(timer);
  }, [sending, mailBusy, pollApprovals]);

  async function answer(callId, approved) {
    setAnswering(callId);
    try { await api(user, '/api/approvals/' + callId, { method: 'POST', body: { approved } }); } catch { /* 이미 처리됨 */ }
    setAnswering('');
    pollApprovals();
  }

  function update(fn) { changeConversation(active.agent_id, fn); }

  async function attachFiles(event) {
    const files = Array.from(event.target.files || []);
    event.target.value = '';
    if (!files.length || !canParse || busy) return;
    if (attachments.length + files.length > MAX_FILES) { notify(`한 번에 파일을 ${MAX_FILES}개까지 첨부할 수 있습니다.`); return; }
    if (files.some(file => file.size === 0 || file.size > MAX_BYTES)) { notify('비어 있지 않은 20MB 이하 파일을 선택해 주세요.'); return; }
    setUploading(true);
    try {
      for (const file of files) {
        const form = new FormData();
        form.append('file', file);
        const uploaded = await api(user, '/api/uploads', { method: 'POST', body: form, signal: controller.current.signal });
        if (!alive.current) return;
        setAttachments(previous => [...previous, uploaded]);
      }
    } catch (error) {
      if (alive.current) notify(error.message);
    } finally {
      if (alive.current) setUploading(false);
    }
  }

  async function send(event) {
    event?.preventDefault();
    const content = input.trim();
    if ((!content && !attachments.length) || busy) return;
    const sentAttachments = permissions['chat.attach'] ? attachments : [];
    if (!content && !sentAttachments.length) return;
    setInput('');
    setAttachments([]);
    update(c => ({ ...c, messages: [...c.messages, { role: 'user', content, attachments: sentAttachments }] }));
    const started = Date.now();
    setSentAt(started);
    setProgress([]);
    setSending(true);
    const steps = [];
    let streamSession = null;
    try {
      const body = conversation.sessionId ? { content, session_id: conversation.sessionId } : { content, agent_id: active.agent_id };
      body.file_ids = sentAttachments.map(file => file.file_id);
      const onEvent = item => {
        if (item.type === 'start') streamSession = item.session_id;
        if (item.type !== 'step' || !alive.current) return;
        steps.push(item);
        setProgress([...steps]);
      };
      const reply = await streamChat(user, body, { signal: controller.current.signal, onEvent })
        ?? await api(user, '/api/chat/messages', { method: 'POST', body, signal: controller.current.signal });
      if (!alive.current) return;
      update(c => ({ sessionId: reply.session_id, messages: [...c.messages, {
        role: 'agent', name: active.name, content: reply.message, events: reply.tool_events, denial: reply.denial, sources: reply.sources,
        seconds: (Date.now() - started) / 1000, progress: steps,
      }] }));
    } catch (error) {
      if (!alive.current) return;
      if (error.streamLost) {
        // 서버는 답을 계속 만든다. 같은 질문을 다시 보내지 않도록 입력은 되돌리지 않고, 새 대화였다면 세션만 이어 둔다
        if (streamSession) update(c => ({ ...c, sessionId: c.sessionId ?? streamSession }));
      } else {
        setInput(content);
        setAttachments(sentAttachments);
        if (error.status === 404 && conversation.sessionId) update(c => ({ ...c, sessionId: null }));
      }
      update(c => ({ ...c, messages: [...c.messages, { role: 'error', content: error.message }] }));
    } finally {
      if (alive.current) { setSending(false); setProgress([]); }
    }
  }

  function extras(message, index) {
    if (message.role !== 'agent') return null;
    const documents = permissions['documents.download'] ? documentsFromEvents(message.events) : [];
    const mail = canMail && conversation.sessionId && message.content && !NO_EVIDENCE.test(message.content)
      && !message.events?.some(event => event.tool_name === 'send_mail');
    if (!documents.length && !mail) return null;
    return <div className="msg-extras">
      <DocumentDownloads user={user} documents={documents} notify={notify} />
      {mail && <MailComposer key={conversation.sessionId + ':' + index} user={user} sessionId={conversation.sessionId} text={message.content} busy={busy}
        onBusyChange={setMailBusy} onResult={response => notify(response.message, response.status === 'sent' ? 'ok' : response.status === 'simulated' ? 'info' : 'error')} />}
    </div>;
  }

  const ActiveIcon = Bot;
  return <DocViewerHost user={user}><section className="chat-main">
    <div className="chat-toolbar">
      <AgentSelect agents={usable} value={active.agent_id} user={user} disabled={busy} showCatalog={permissions.agents}
        recentIds={recentConversations(chatHistory).map(thread => thread.agentId)}
        onChange={id => { setActiveId(id); setInput(''); setAttachments([]); }} />
      <span className="chat-toolbar-desc" title={active.description}>{active.description || '설명 없음'}</span>
      <button type="button" className="btn btn-sm" disabled={busy || !conversation.messages.length}
        onClick={() => { newConversation(active.agent_id); setInput(''); setAttachments([]); }}><Plus size={15} />새 대화</button>
    </div>
    {active.hidden_doc_count > 0 && <div className="chat-banner"><HiddenDocsNotice count={active.hidden_doc_count} /></div>}
    <div className="chat-scroll">
      {conversation.messages.length ? <div className="thread" aria-live="polite">
        {conversation.messages.map((message, index) => <Message key={index} message={message} theme={theme} extras={extras(message, index)} />)}
        {sending && <article className="msg agent live" aria-busy="true">
          <span className="avatar agent msg-avatar"><ActiveIcon size={16} aria-hidden="true" /></span>
          <div className="msg-main">
            <header className="msg-head"><strong>{active.name}</strong><Elapsed since={sentAt} /></header>
            {progress.length > 0 && <AgentFlow steps={progress} theme={theme} />}
            <p className="pending-line" role="status"><Spinner size={15} />{progress.length ? summarizeFlow(progress) + ' …' : '답을 만드는 중입니다…'}</p>
          </div>
        </article>}
        {approvals.map(item => <ApprovalCard key={item.call_id} item={item} busy={answering === item.call_id} onAnswer={answer} />)}
        <div ref={chatEnd} />
      </div> : <div className="welcome">
        <span className="welcome-avatar"><ActiveIcon size={26} aria-hidden="true" /></span>
        <p className="welcome-agent">{active.name}</p>
        <h1>무엇을 도와드릴까요?</h1>
        <p className="welcome-desc">{active.description || '설명 없음'}</p>
        {suggestions.length > 0 && <div className="suggestions">
          {suggestions.map(({ name, description, icon: Icon, example }) => <button key={name} type="button" className="suggestion"
            disabled={!permissions['chat.send']} onClick={() => { setInput(example); textarea.current?.focus(); }}>
            <span className="suggestion-head"><span className="suggestion-icon"><Icon size={16} aria-hidden="true" /></span><strong>{name}</strong><ChevronRight size={15} aria-hidden="true" /></span>
            <span className="suggestion-desc">{description}</span>
            <span className="suggestion-example">“{example}”</span>
          </button>)}
        </div>}
      </div>}
    </div>
    <div className="composer-wrap">
      {permissions['chat.send'] ? <form className={'composer' + (busy ? ' busy' : '')} onSubmit={send}>
        <AttachmentChips files={attachments} disabled={busy} onRemove={id => setAttachments(previous => previous.filter(item => item.file_id !== id))} />
        {uploading && <p role="status" className="composer-status"><Spinner size={14} />파일을 올리는 중입니다…</p>}
        <textarea ref={textarea} aria-label="메시지" readOnly={sending} rows={1} maxLength={4000} value={input}
          onChange={event => setInput(event.target.value)} placeholder={`${active.name}에게 업무를 요청하세요`}
          onKeyDown={event => {
            if (event.key === 'Enter' && !event.shiftKey && !event.nativeEvent.isComposing && event.keyCode !== 229) {
              event.preventDefault();
              send();
            }
          }} />
        <div className="composer-bar">
          <input type="file" ref={fileInput} hidden multiple onChange={attachFiles} aria-label="문서 파일 선택" accept={ACCEPT} />
          {permissions['chat.attach'] && <button type="button" className="btn btn-icon btn-ghost btn-sm" aria-label="파일 첨부"
            disabled={!canParse || busy || attachments.length >= MAX_FILES}
            title={canParse ? '파일 첨부 · 최대 5개, 각 20MB' : '에이전트에 업로드 문서 읽기 도구를 추가해 주세요.'}
            onClick={() => fileInput.current.click()}><Paperclip size={17} /></button>}
          <span className="composer-hint">{permissions['chat.attach'] && !canParse ? '파일을 읽으려면 에이전트에 업로드 문서 읽기 도구를 추가하세요.'
            : <><span className="kbd">Enter</span> 보내기 · <span className="kbd">Shift</span>+<span className="kbd">Enter</span> 줄바꿈</>}</span>
          <button className="btn btn-primary btn-icon composer-send" aria-label="메시지 보내기" disabled={(!input.trim() && !attachments.length) || busy}>
            {sending ? <Spinner size={17} /> : <ArrowUp size={18} />}</button>
        </div>
      </form> : <p className="notice lock readonly-note"><CircleAlert size={15} aria-hidden="true" /><span>메시지를 보낼 권한이 없습니다. 관리자에게 문의하세요.</span></p>}
    </div>
  </section></DocViewerHost>;
}
