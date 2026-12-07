import React, { useCallback, useEffect, useRef, useState } from 'react';
import { createRoot } from 'react-dom/client';
import {
  ArrowUp, Bell, Bot, FolderOpen, Braces, Check, ChevronRight, CircleAlert, Copy, ExternalLink, FileText, Inbox, LayoutDashboard, LayoutTemplate, ListChecks,
  LoaderCircle, Lock, Pencil, MessageSquare, Paperclip, Plus, Power, PowerOff, Search, Share2, ShieldCheck,
  LogOut, Moon, PanelLeftClose, PanelLeftOpen, Sparkles, Sun, Trash2, Undo2, UserRound, Workflow, Wrench, X,
} from 'lucide-react';
import './style.css';
import LoginScreen from './LoginScreen';
import { ToolCatalog, ToolPicker } from './tool-visual';
import AgentSelect from './AgentSelect';
import { failedToolSummary } from './tool-status';
import { request } from './api';
import { InboxPage } from './inbox';
import { DocumentDownloads, DocumentsPage, documentsFromEvents } from './documents';
import { savedReports, ReportContent } from './report-export';
import { MailComposer } from './mail-compose';
import {
  emptyChatHistory, currentConversation, updateConversation,
  startNewConversation, openConversation, conversationTitle, recentConversations,
  addSavedConversations, loadConversation, turnsToMessages, removeConversation,
} from './chat-history';
import { AdminKnowledgePage, KnowledgeIcon, KnowledgePage } from './knowledge';
import { AdminManagement } from './admin-management';
import { MembersPage } from './members';
import { makeWorkflowDraft, WorkflowWorkspace } from './workflow-workspace';
import { initialWorkflow, restoreWorkflow, workflowFromAgent } from './workflow-graph';
import { ActivityLogs } from './activity-logs';
import { AdminDashboard } from './admin-dashboard';
import { AdminAgents } from './admin-agents';
import { AgentWorkflowMembers } from './agent-workflow-members';
import { AdminTools } from './admin-tools';
import { DocPicker, HiddenDocsNotice, pinnedIds } from './doc-picker';
import AgentFlow, { summarize as summarizeFlow } from './agent-flow';
import { getLang, t, tf, useLang } from './i18n';
import LangToggle from './lang-toggle';

// ── 백엔드 API ──────────────────────────────────────────────
// /api 는 vite.config.js 의 프록시가 FastAPI 서버(기본 http://localhost:8000)로 넘긴다.
// 서버가 AUTH_MODE=dev 면 X-User-Id 헤더로 사용자를 고른다 (config/dev_users.yaml).
// AUTH_MODE=session 이면 로그인 쿠키로 누구인지 정하고, 서버는 X-User-Id 를 무시한다.

class ApiError extends Error {
  constructor(status, message, data = null) { super(message); this.status = status; this.data = data; }
}

async function api(user, path, { method = 'GET', body, signal } = {}) {
  let res;
  try {
    res = await fetch(path, {
      method, signal,
      headers: { 'X-User-Id': user, ...(body !== undefined && !(body instanceof FormData) && { 'Content-Type': 'application/json' }) },
      body: body instanceof FormData ? body : body !== undefined ? JSON.stringify(body) : undefined,
    });
  } catch {
    throw new ApiError(0, t('서버에 연결할 수 없습니다. 백엔드(uvicorn)가 켜져 있는지 확인하세요.'));
  }
  if (res.status === 204) return null;
  const data = await res.json().catch(() => null);
  if (res.status === 401) dispatchEvent(new Event('auth-expired'));  // 로그인 모드: 로그인 화면으로
  if (!res.ok) {
    const detail = data?.detail;
    const text = typeof detail === 'string' ? detail : Array.isArray(detail) ? detail.map(d => d.msg).join(', ')
      : detail?.message ?? res.statusText;
    throw new ApiError(res.status, text, data);
  }
  return data;
}

// 답을 기다리는 동안 진행 단계를 받는 스트리밍 요청 (POST /api/chat/messages/stream, SSE).
// 이벤트마다 onEvent 를 부르고, 마지막 result 는 POST /api/chat/messages 응답과 같은 모양으로 돌려준다.
// 스트리밍 엔드포인트가 없거나(옛 서버) 연결부터 안 되면 null → 부르는 쪽이 기존 POST /messages 로 다시 보낸다.
// 진행 중에 끊기면 서버는 답을 끝까지 만들어 대화에 저장하므로, 같은 질문을 다시 보내지 않고 오류로 알린다.
async function streamChat(user, body, { signal, onEvent }) {
  let res;
  try {
    res = await fetch('/api/chat/messages/stream', {
      method: 'POST', signal, headers: { 'X-User-Id': user, 'Content-Type': 'application/json' }, body: JSON.stringify(body),
    });
  } catch (error) {
    if (error.name === 'AbortError') throw error;
    return null;
  }
  if (!res.ok) {
    const data = await res.json().catch(() => null);
    if (res.status === 405 || (res.status === 404 && data?.detail === 'Not Found')) return null;  // 스트리밍을 모르는 서버
    if (res.status === 401) dispatchEvent(new Event('auth-expired'));
    const detail = data?.detail;
    throw new ApiError(res.status, typeof detail === 'string' ? detail : Array.isArray(detail) ? detail.map(d => d.msg).join(', ') : res.statusText);
  }
  const reader = res.body.pipeThrough(new TextDecoderStream()).getReader();
  let buffer = '';
  try {
    for (;;) {
      const { value, done } = await reader.read();
      if (done) break;
      buffer += value;
      let end;
      while ((end = buffer.indexOf('\n\n')) >= 0) {
        const chunk = buffer.slice(0, end);
        buffer = buffer.slice(end + 2);
        for (const line of chunk.split('\n')) {
          if (!line.startsWith('data: ')) continue;  // ': keepalive' 같은 줄은 건너뜀
          const event = JSON.parse(line.slice(6));
          if (event.type === 'result') return event;
          if (event.type === 'error') throw new ApiError(event.status, event.message);
          onEvent(event);
        }
      }
    }
  } catch (error) {
    if (error instanceof ApiError || error.name === 'AbortError') throw error;
  }
  throw Object.assign(new ApiError(0, t('진행 상황 연결이 끊겼습니다. 답은 서버에서 계속 만들어 대화 기록에 저장되니, 잠시 뒤 최근 대화에서 다시 열어 확인해 주세요.')), { streamLost: true });
}

// 지나간 답의 진행 과정. 답이 오면 그래프를 접고 한 줄 요약만 남긴다 (누르면 다시 펼침)
function ProgressReplay({ steps }) {
  const [open, setOpen] = useState(false);
  if (!steps?.length) return null;
  return <>
    <button type="button" className="flow-toggle" aria-expanded={open} onClick={() => setOpen(!open)}>
      <Workflow size={14} />{t(open ? '진행 과정 접기' : '진행 과정')} <span className="flow-path">{summarizeFlow(steps)}</span>
    </button>
    {open && <AgentFlow steps={steps} finished />}
  </>;
}

// ── 화면 정의 ───────────────────────────────────────────────

const navigation = [
  { id: 'chat', name: '작업 채팅', detail: '에이전트와 대화', icon: MessageSquare, color: '#78aaff' },
  { id: 'create', name: '에이전트 만들기', detail: '자연어로 초안 생성', icon: Sparkles, color: '#ba97ff' },
  { id: 'agents', name: '에이전트 목록', detail: '내 것·공유받은 것', icon: Bot, color: '#65ddb0' },
  { id: 'inbox', name: '알림함', detail: '만기 알림·고객 안내 결과', icon: Bell, color: '#ffd166' },
  { id: 'documents', name: '작업 결과', detail: '에이전트가 만든 결과 확인·다운로드', icon: FolderOpen, color: '#9be38c' },
  { id: 'shares', name: '공유 요청', detail: '승인·요청 내역', icon: Inbox, color: '#f17fa8' },
  { id: 'templates', name: '시나리오 템플릿', detail: '사전 구성으로 시작', icon: LayoutTemplate, color: '#f6b273' },
  { id: 'tools', name: '도구 목록', detail: '등록된 도구 보기', icon: Wrench, color: '#74d5e4' },
  { id: 'knowledge', name: '사내 문서', detail: '검색할 수 있는 문서 보기', icon: KnowledgeIcon, color: '#a8c7fa' },
];

const adminNavigation = [
  { id: 'admin-home', name: '홈', detail: '운영 현황', icon: LayoutDashboard, color: '#78aaff' },
  { id: 'admin-agents', name: '에이전트 관리', detail: '부서·공유 범위·권한 등급', icon: Bot, color: '#65ddb0' },
  { id: 'admin-shares', name: '공유 요청 승인', detail: '대기 요청·승인 및 반려 이력', icon: Inbox, color: '#f17fa8' },
  { id: 'admin-members', name: '구성원', detail: '부서·직급·권한 등급', icon: UserRound, color: '#78aaff' },
  { id: 'admin-tools', name: '도구 관리', detail: '도구별 활성 상태', icon: Wrench, color: '#74d5e4' },
  { id: 'admin-knowledge', name: '사내 문서 관리', detail: '문서 조회·등록', icon: KnowledgeIcon, color: '#a8c7fa' },
  { id: 'admin-permissions', name: '관리', detail: '구성원 정보와 페이지·기능 권한 설정', icon: ShieldCheck, color: '#ba97ff' },
  { id: 'admin-logs', name: '사용자 로그', detail: '기간·부서·구성원별 활동', icon: ListChecks, color: '#f6b273' },
];

const developerPage = { id: 'developer', name: 'Workflow', icon: Workflow, color: '#ba97ff' };

function AdminHome({ loadSummary }) {
  return <div className="admin-home">
    <AdminDashboard loadSummary={loadSummary} />
  </div>;
}

// 채팅 첫 화면의 빠른 예시 (시나리오 템플릿은 서버의 /api/templates)
const quickExamples = [
  { name: '회의록 정리', description: '회의 메모에서 결정 사항과 후속 작업을 정리합니다.', system_prompt: '회의 메모를 읽고 핵심 논의, 결정 사항, 담당자와 기한이 포함된 후속 작업을 정리하세요.', tools: [], icon: FileText, example: '신규 기능 회의\n결정: 다음 배포에 검색 필터 추가\n후속 작업: 지민이 금요일까지 시안 작성' },
  { name: '코드 리뷰', description: '공유한 코드를 검토하는 흐름으로 시작합니다.', system_prompt: '코드의 정확성, 예외 처리, 가독성을 검토하고 수정 우선순위를 제시하세요.', tools: [], icon: Braces, example: 'function divide(a, b) { return a / b; }' },
  { name: '계산 도우미', description: '사칙연산 도구로 숫자를 계산합니다.', system_prompt: '숫자 계산은 반드시 도구로 하고, 계산식과 결과를 짧게 답하세요.', tools: ['add', 'subtract', 'multiply'], icon: ListChecks, example: '123 곱하기 45 계산해줘' },
];

const SCOPE = { personal: '개인', dept: '부서 공유', company: '전사 공유' };
const STATUS = { active: '사용 중', disabled: '비활성' };
const REQUEST_STATUS = { pending: '대기', approved: '승인', rejected: '반려' };
const blank = { name: '', description: '', system_prompt: '', tools: [] };
const EFFECT = { read: '조회', write: '등록·변경', send: '발송' };
// 이름표 묶음(EFFECT 등)을 그릴 때 값만 화면 언어로 바꾼다 (키는 그대로)
const translated = map => Object.fromEntries(Object.entries(map).map(([key, value]) => [key, t(value)]));
// 같은 한국어가 자리마다 다른 영어가 되는 경우 (버튼 '승인' = Approve, 상태 '승인' = Approved)
const inLang = (ko, en) => (getLang() === 'en' ? en : ko);
const REQUEST_STATUS_EN = { pending: 'Pending', approved: 'Approved', rejected: 'Rejected' };

// 업무 분류(domain)별로 묶는다. 분류가 없는 툴은 '기타'.
function groupTools(tools) {
  const groups = new Map();
  for (const tool of tools) {
    const key = tool.domain || '기타';
    groups.set(key, [...(groups.get(key) ?? []), tool]);
  }
  return [...groups];
}
const DEFAULT_AGENT = { agent_id: null, name: '기본 에이전트', description: '모든 도구를 쓰는 기본 에이전트' };
const themeKey = 'agent-workspace.theme.v1';

// 라이트·다크: 저장한 값이 없으면 OS 설정을 따른다 (로그인 화면도 같은 테마)
function readTheme() {
  try { const saved = localStorage.getItem(themeKey); if (saved === 'light' || saved === 'dark') return saved; } catch { /* 없음 */ }
  return matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'light';
}
document.documentElement.dataset.theme = readTheme();
const userKey = 'agent-workspace.user.v2';  // v2: 아이디가 사번(E1001…)으로 바뀜. v1 에 남은 kim 등은 무시

function currentPage() {
  const route = location.hash.slice(1);
  return [...navigation, developerPage, ...adminNavigation].some(({ id }) => id === route) ? route : 'chat';
}

function readUser() {
  try { return localStorage.getItem(userKey) || 'E1001'; } catch { return 'E1001'; }
}

function lockReason(agent, user) {
  if (agent.owner_user_id !== user && !agent.can_delete) return '다른 사람의 에이전트라 수정할 수 없습니다.';
  if (agent.scope !== 'personal') return '공유 중인 에이전트는 수정할 수 없습니다. 공유를 해제하면 수정할 수 있어요.';
  if (agent.pending_share_scope) return '공유 승인 대기 중이라 수정할 수 없습니다.';
  return '수정 권한이 없습니다.';
}

// LLM 답의 **굵게**, `코드` 만 표시한다 (HTML 은 해석하지 않는다).
// \( \* 처럼 역슬래시로 막은 기호는 기호 그대로 보여 준다 (서버가 규정 원문을 인용할 때 기호를 이렇게 막는다).
// 가린 이름(홍*동)처럼 별표가 든 글자도 **홍*동** 이면 굵게 보인다.
const ESCAPED = /\\([\\`*_{}[\]()<>#|])/g;
// [이름](https://...) 과 맨 주소는 Google 주소(Drive 결과 링크)일 때만 누를 수 있게 한다. 다른 주소는 글자로 둔다.
const LINK = /^\[([^\]\n]+)\]\((https:\/\/[^)\s]+)\)$/;
function googleUrl(url) {
  try {
    const parsed = new URL(url);
    return parsed.protocol === 'https:' && (parsed.hostname === 'google.com' || parsed.hostname.endsWith('.google.com')) ? parsed.href : null;
  } catch { return null; }
}
function RichText({ text }) {
  return text.split(/(\[[^\]\n]+\]\(https:\/\/[^)\s]+\)|https:\/\/[^\s)<>]+|\\[\\`*_{}[\]()<>#|]|\*\*(?:\\.|[^\n])+?\*\*|`[^`]+`)/g).map((part, index) => {
    const link = part.match(LINK);
    if (link) { const href = googleUrl(link[2]); return href ? <a key={index} href={href} target="_blank" rel="noopener noreferrer">{link[1]}</a> : part; }
    if (part.startsWith('https://')) { const href = googleUrl(part); return href ? <a key={index} href={href} target="_blank" rel="noopener noreferrer">{part}</a> : part; }
    if (part.length === 2 && part[0] === '\\') return part[1];
    if (part.startsWith('**') && part.endsWith('**') && part.length > 4) return <strong key={index}>{part.slice(2, -2).replace(ESCAPED, '$1')}</strong>;
    if (part.startsWith('`') && part.endsWith('`') && part.length > 2) return <code key={index}>{part.slice(1, -1)}</code>;
    return part;
  });
}

// 답 본문: 줄 단위로 목록(- , 1.)을 묶고, "근거:" 줄은 따로 표시한다. HTML 은 해석하지 않는다.
// 답에 걸린 시간: 보낸 순간부터 답이 올 때까지 (계획·도구 실행·답 쓰기 전부 포함)
function formatSeconds(seconds) {
  if (seconds < 60) return tf('{s}초', { s: seconds < 10 ? seconds.toFixed(1) : Math.round(seconds) });
  return tf('{m}분 {s}초', { m: Math.floor(seconds / 60), s: Math.round(seconds % 60) });
}

function Elapsed({ since }) {
  const [now, setNow] = useState(Date.now());
  useEffect(() => {
    const timer = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(timer);
  }, []);
  const seconds = Math.max(0, Math.floor((now - since) / 1000));
  return <span className="answer-time live">{tf('{time} 지남', { time: seconds < 60 ? tf('{s}초', { s: seconds }) : formatSeconds(seconds) })}</span>;
}

const NAV_KEY = 'agent-workspace.nav-collapsed.v1';

// 답 본문 표시: 문단·목록·제목(#)·표(| 칸 |)를 그린다. 표는 마크다운 표 그대로 (시장 조회·정리 답 등).
function tableCells(line) {
  return line.replace(/^\|/, '').replace(/\|$/, '').split('|').map(cell => cell.trim());
}

function Formatted({ text }) {
  const blocks = [];
  for (const raw of text.split('\n')) {
    const line = raw.trim();
    const last = blocks[blocks.length - 1];
    if (/^\|.*\|$/.test(line)) {  // 표 한 줄
      if (last?.kind === 'table') last.items.push(line); else blocks.push({ kind: 'table', items: [line] });
      continue;
    }
    const heading = line.match(/^(#{1,4})\s+(.*)$/);
    if (heading) { blocks.push({ kind: 'h', level: heading[1].length, items: [heading[2]] }); continue; }
    const quoted = line.match(/^>\s?(.*)$/);  // 인용 (규정 원문): 이어지는 > 줄은 한 덩어리
    if (quoted) {
      if (last?.kind === 'quote') last.items.push(quoted[1]); else blocks.push({ kind: 'quote', items: [quoted[1]] });
      continue;
    }
    const bullet = line.match(/^[-*•]\s+(.*)$/);
    const numbered = line.match(/^\d+[.)]\s+(.*)$/);
    const kind = bullet ? 'ul' : numbered ? 'ol' : line ? 'p' : 'gap';
    const body = bullet?.[1] ?? numbered?.[1] ?? line;
    if ((kind === 'ul' || kind === 'ol') && last?.kind === kind) last.items.push(body);
    else if (kind !== 'gap') blocks.push({ kind, items: [body] });
  }
  return <div className="formatted">{blocks.map((block, index) => {
    if (block.kind === 'ul') return <ul key={index}>{block.items.map((item, i) => <li key={i}><RichText text={item} /></li>)}</ul>;
    if (block.kind === 'ol') return <ol key={index}>{block.items.map((item, i) => <li key={i}><RichText text={item} /></li>)}</ol>;
    if (block.kind === 'h') return <p key={index} className={'answer-heading level-' + block.level}><RichText text={block.items[0]} /></p>;
    if (block.kind === 'quote') return <blockquote key={index} className="answer-quote">{block.items.map((item, i) =>
      <p key={i}><RichText text={item} /></p>)}</blockquote>;
    if (block.kind === 'table') {
      const rows = block.items.map(tableCells);
      const ruleAt = rows.findIndex(cells => cells.every(cell => /^:?-{2,}:?$/.test(cell)));
      const align = ruleAt >= 0 ? rows[ruleAt].map(cell => cell.endsWith(':') ? 'right' : 'left') : [];
      const head = ruleAt === 1 ? rows[0] : null;
      const body = rows.filter((_, i) => i !== ruleAt && !(head && i === 0));
      return <div key={index} className="answer-table"><table>
        {head && <thead><tr>{head.map((cell, i) => <th key={i} style={{ textAlign: align[i] }}><RichText text={cell} /></th>)}</tr></thead>}
        <tbody>{body.map((cells, r) => <tr key={r}>{cells.map((cell, i) => <td key={i} style={{ textAlign: align[i] }}><RichText text={cell} /></td>)}</tr>)}</tbody>
      </table></div>;
    }
    const [line] = block.items;
    if (/^\**근거\**\s*[:：]/.test(line)) return <p key={index} className="cite-line"><RichText text={line} /></p>;
    return <p key={index}><RichText text={line} /></p>;
  })}</div>;
}

function Badge({ children, tone = '' }) {
  return <span className={'badge ' + tone}>{children}</span>;
}

// ── 에이전트 편집 폼 ────────────────────────────────────────

function AgentEditor({ draft, tools, docs, onSave, submitLabel, disabled = false, busy = false, suggested = [], withExample = false,
  withWorkflowInput = false, onCancel }) {
  const [form, setForm] = useState(() => docs ? { ...draft, doc_ids: pinnedIds(draft) } : draft);
  const set = (key, value) => setForm(previous => ({ ...previous, [key]: value }));
  const ready = form.name.trim() && (withWorkflowInput || form.system_prompt.trim());
  return <form className="panel editor" onSubmit={event => {
    event.preventDefault();
    if (ready && !disabled && !busy) onSave({ ...form, name: form.name.trim(), description: form.description.trim(),
      system_prompt: withWorkflowInput ? form.system_prompt : form.system_prompt.trim() });
  }}>
    <fieldset disabled={disabled || busy} className="editor-fields">
      <div className="form-grid">
        <label>{t('이름')}<input required maxLength={100} value={form.name} onChange={event => set('name', event.target.value)} /></label>
        <label>{t('설명')}<input maxLength={1000} value={form.description} onChange={event => set('description', event.target.value)} /></label>
      </div>
      <label>{t('시스템 프롬프트')}<textarea required={!withWorkflowInput} maxLength={4000} rows={6} value={form.system_prompt} onChange={event => set('system_prompt', event.target.value)} /></label>
      {withWorkflowInput && <label>{t('에이전트에게 줄 입력')}<textarea maxLength={4000} rows={3} value={form.prompt ?? ''}
        placeholder="{{last}}" onChange={event => set('prompt', event.target.value)} /></label>}
      {withExample && <label>{t('요청 예시')} <small className="muted">· {t('이 템플릿으로 만든 에이전트에게 보낼 만한 요청')}</small><input maxLength={500} value={form.example ?? ''} onChange={event => set('example', event.target.value)} /></label>}
      <fieldset>
        <legend>{t('도구')} <small className="muted">· {t('관리자가 등록한 도구 중에서 고릅니다. 실제 실행 여부는 실행할 때 권한 정책이 판정합니다.')}</small></legend>
        {suggested.some(name => !form.tools.includes(name)) && <p className="suggest-note">
          <CircleAlert size={15} /> <b>{t('추천')}</b> {t('표시된 도구는 데이터를 등록·변경하거나 무언가를 보냅니다. 이 에이전트에 정말 필요한지 확인하고 직접 체크하세요.')}
        </p>}
        <ToolPicker tools={tools} selected={form.tools} suggested={suggested} onChange={value => set('tools', value)} effectLabel={translated(EFFECT)} Badge={Badge} />
      </fieldset>
      {docs && <fieldset>
        <legend>{t('참고 문서 고정')} <small className="muted">· {t('내가 볼 수 있는 문서 중에서 고릅니다. 고정하면 이 에이전트는 그 문서 안에서만 찾고, 필요 등급은 고정 문서 중 가장 높은 등급입니다.')}</small></legend>
        <DocPicker docs={docs} pinned={draft.docs ?? []} selected={form.doc_ids ?? []} onChange={value => set('doc_ids', value)}
          hiddenCount={draft.hidden_doc_count ?? 0} serverGrade={draft.required_grade ?? 1} Badge={Badge} />
      </fieldset>}
    </fieldset>
    {!disabled && <div className="actions">{onCancel && <button type="button" className="quiet" disabled={busy} onClick={onCancel}>{t('취소')}</button>}<button className="primary" disabled={!ready || busy}>
      {busy ? <LoaderCircle size={16} className="spin" /> : <Check size={16} />}{submitLabel}
    </button></div>}
  </form>;
}

// ── 역할 지시 검토 표시 (가드레일 HITL) ──────────────────────
// 서버 규칙이 역할 지시에서 검토가 필요한 문장을 찾으면 표시만 한다. 막지 않고 사람이 보고 정한다.
// 주의(빨강): 저장·공유할 때 사유가 필요하다. 확인(노랑): 그대로 저장되고 공유 승인자에게 같이 보인다.
const REVIEW_LEVEL = { caution: '주의', check: '확인' };

// 409 응답에 검토 결과가 있으면 돌려준다 (사유 없이 '주의' 문장을 저장하려 할 때)
const reviewOf = error => (error?.status === 409 && error.data?.detail?.review) || null;

function PromptReview({ review, title = '역할 지시 검토' }) {
  if (!review || review.level === 'ok' || !review.flags?.length) return null;
  return <div className={'prompt-review ' + review.level} role="status">
    <strong><CircleAlert size={15} /> {title} · {REVIEW_LEVEL[review.level]}</strong>
    <ul>{review.flags.map((flag, index) => <li key={index} className={flag.level}>
      <Badge tone={flag.level === 'caution' ? 'off' : 'wait'}>{REVIEW_LEVEL[flag.level]}</Badge>
      <q>{flag.sentence}</q>
      <small>{flag.reasons.join(' · ')}</small>
    </li>)}</ul>
  </div>;
}

// 저장하려는데 '주의' 표시가 있을 때: 고치거나, 사유를 적고 이대로 저장한다
function ReviewGate({ pending, onEdit, onConfirm, busy }) {
  const [reason, setReason] = useState('');
  if (!pending) return null;
  return <div className="panel review-gate">
    <PromptReview review={pending.review} title="저장 전에 확인해 주세요" />
    <p className="muted">규칙이 표시한 문장입니다. 업무상 필요한 문장이면 사유를 적고 이대로 저장할 수 있습니다. 결정은 기록에 남습니다.</p>
    <label>이대로 저장하는 사유<input maxLength={500} value={reason} onChange={event => setReason(event.target.value)} placeholder="예: 조회 전용이라 승인 단계가 없음을 안내하는 문장" /></label>
    <div className="actions">
      <button type="button" className="quiet" onClick={onEdit}><Pencil size={15} />고치기</button>
      <button type="button" className="primary" disabled={!reason.trim() || busy} onClick={() => onConfirm(reason.trim())}><Check size={16} />이대로 저장</button>
    </div>
  </div>;
}

// ── 작업 채팅 ───────────────────────────────────────────────

// 툴 실행 내역을 사람이 읽는 한 줄로. 모르는 툴은 결과 앞부분만 보여 준다.
const OPERATORS = { add: '+', subtract: '−', multiply: '×' };

function parseJson(text) {
  try { return JSON.parse(text); } catch { return null; }
}

function summarize(event, denial) {
  if (!event.ok) return t(failedToolSummary(event, denial));
  const data = parseJson(event.result);
  const args = event.arguments ?? {};
  if (event.tool_name === 'search_report_templates' && data?.matches) return tf('{n}개 양식 찾음', { n: data.matches.length });
  if (event.tool_name === 'get_report_template' && data?.template) return tf('{name} · 버전 {version} · 전체 항목 확인', { name: data.template.name, version: data.template.version });
  if (event.tool_name === 'market_snapshot' && data?.fx) {
    return `${data.base_date} · ${tf('{n}개 통화', { n: data.fx.filter(item => !item.missing).length })}${data.mode === 'replay' ? ' · ' + t('기록 재생') : ''}`;
  }
  if (event.tool_name === 'save_morning_report' && data?.report_id) {
    return `${data.template?.name ? data.template.name + ' · ' : ''}${data.base_date} · ${t('저장 완료')} · ${t(data.check?.passed ? '요약 검사 통과' : '요약 제외')}${data.mode === 'replay' ? ' · ' + t('기록 재생') : ''}`;
  }
  if (event.tool_name === 'get_morning_report' && data?.report_id) return `${data.base_date} · ${t('저장한 리포트 확인')}`;
  if (event.tool_name === 'parse_doc' && data?.filename) {
    return `${data.filename} · ${t(data.read_status?.scope === 'selected_passages' ? '관련 문단 확인' : '읽기 완료')}${data.tables ? ' · ' + tf('표 {n}개', { n: data.tables }) : ''}${data.truncated ? ' · ' + t('일부만 읽음') : ''}`;
  }
  if (event.tool_name === 'search_doc' && data?.matches) {
    return `"${args.query ?? data.query}" · ${data.matches.length ? tf('{n}건 찾음', { n: data.matches.length }) : t('찾지 못함')}`;
  }
  if (event.tool_name === 'get_doc_chunk' && data?.title) return `${data.title} ${data.location ?? ''}`.trim();
  if (event.tool_name === 'today' && data?.date) return `${data.date} ${data.weekday ?? ''}`.trim();
  if (OPERATORS[event.tool_name]) return `${args.a} ${OPERATORS[event.tool_name]} ${args.b} = ${event.result}`;
  if (event.tool_name === 'fill_document' && data) return data.created ? `${data.document_title ?? t('문서')} · ${t('만듦')}` : (data.message ?? t('만들 내용 없음'));
  if (event.tool_name === 'prepare_maturity_notices' && data) {
    return [tf('보낼 고객 {n}명', { n: data.count ?? data.notices?.length ?? 0 }), data.already?.length && tf('이미 보냄 {n}명', { n: data.already.length }),
      data.skipped?.length && tf('이메일 없음 {n}명', { n: data.skipped.length })].filter(Boolean).join(' · ');
  }
  if (event.tool_name === 'send_maturity_notice' && data?.sent) return `${data.customer} · ${t('보냄')}`;
  if (event.tool_name === 'loans_maturing' && Array.isArray(data?.items)) return tf('담당 대출 {n}건', { n: data.items.length });
  // 그 밖의 툴: JSON 결과는 그대로 보여 주지 않는다 (내부 값은 '자세히'에서)
  if (data && typeof data === 'object') return t('완료');
  return event.result.length > 60 ? event.result.slice(0, 60) + '…' : event.result;
}

function ToolEvents({ events, denial }) {
  if (!events?.length && !denial) return null;
  return <details className="tool-events">
    <summary>
      {events?.map(event => <span key={event.call_id} className={'event ' + (event.ok ? 'ok' : 'fail')}>
        {event.ok ? <Check size={13} /> : <X size={13} />}<strong>{event.display_name}</strong>{summarize(event, denial)}
      </span>)}
      {denial && <span className="event fail"><CircleAlert size={13} />{t({ deny: '권한 없음', rejected: '승인 거절', timeout: '승인 시간 초과' }[denial.kind] ?? denial.kind)} · {denial.display_name}</span>}
      <span className="more">{t('자세히')}</span>
    </summary>
    <div className="event-raw">{events?.map(event => <div key={event.call_id}>
      <strong>{event.display_name}</strong> <code>{event.tool_name}</code>
      <pre>{JSON.stringify(event.arguments, null, 2)}{'\n→ '}{event.result}</pre>
    </div>)}</div>
  </details>;
}

// Drive 도구 결과(목록·검색·읽기)에 있는 파일을 "열기" 버튼 목록으로 보여 준다. 모델이 답에 링크를 쓰지 않아도 나온다.
// 링크는 Google 주소만 쓴다 (googleUrl). 열면 Google 이 그 브라우저의 로그인 계정으로 권한을 다시 확인한다.
const DRIVE_TOOLS = new Set(['list_drive_files', 'search_drive', 'read_drive_file']);
const DRIVE_SHOWN = 8;
function driveKind(file) {
  if (file.type === 'folder') return '폴더';
  const mime = file.mime_type || '';
  if (mime.includes('google-apps.spreadsheet')) return 'Google 시트';
  if (mime.includes('google-apps.document')) return 'Google 문서';
  if (mime.includes('google-apps.presentation')) return 'Google 슬라이드';
  const ext = (file.name || '').trim().match(/\.([A-Za-z0-9]{1,5})$/);
  return ext ? ext[1].toUpperCase() : '파일';
}
function driveFilesFromEvents(events = []) {
  const files = new Map();
  for (const event of events) {
    if (!event.ok || !DRIVE_TOOLS.has(event.tool_name)) continue;
    let data;
    try { data = JSON.parse(event.result); } catch { continue; }
    const read = event.tool_name === 'read_drive_file';
    for (const file of read ? [data] : data?.files ?? []) {
      const href = file?.link && googleUrl(file.link);
      if (!href || !file.file_id) continue;
      const known = files.get(file.file_id);
      files.set(file.file_id, { ...known, ...file, href, read: read || known?.read });
    }
  }
  return [...files.values()].sort((a, b) => Number(!!b.read) - Number(!!a.read));
}
function DriveFiles({ events }) {
  const [all, setAll] = useState(false);
  const files = driveFilesFromEvents(events);
  if (!files.length) return null;
  // 파일을 읽어서 답했으면 읽은 파일만 보여 주고, 찾는 과정에서 나온 검색 결과는 접어 둔다.
  // 목록·검색만 한 답(파일 목록을 물은 경우)은 목록이 답이므로 앞의 8개를 보여 준다.
  const used = files.filter(file => file.read);
  const main = used.length ? used : files.slice(0, DRIVE_SHOWN);
  const rest = used.length ? files.filter(file => !file.read) : files.slice(DRIVE_SHOWN);
  const shown = all ? [...main, ...rest] : main;
  return <div className="drive-files">
    <span className="sources-title"><FolderOpen size={14} />{used.length ? 'Google Drive · 이 답에 사용한 파일' : 'Google Drive'}</span>
    <ul>{shown.map(file => <li key={file.file_id}>
      {file.type === 'folder' ? <FolderOpen size={16} className="drive-icon" /> : <FileText size={16} className="drive-icon" />}
      <span className="drive-name">{(file.name || '').trim()}
        <small>{driveKind(file)}{file.modified ? ' · ' + file.modified.slice(0, 10) : ''}{file.read && all ? ' · 이 답에 사용' : ''}</small></span>
      <a className="drive-open" href={file.href} target="_blank" rel="noopener noreferrer">열기<ExternalLink size={13} /></a>
    </li>)}</ul>
    {rest.length > 0 && <button type="button" className="drive-more" onClick={() => setAll(!all)}>
      {all ? '접기' : used.length ? `찾는 중에 나온 다른 파일 ${rest.length}개 보기` : `${rest.length}개 더 보기`}</button>}
  </div>;
}

// 문서를 검색했거나 답에 "근거:"를 달았는데 원문을 하나도 열지 않았으면,
// 모델이 제목만 보거나 아예 지어낸 내용일 수 있다 (qwen3:8b 에서 실제로 자주 생김)
function Sources({ items = [], searched = false, cited = false }) {
  const unread = (searched || cited) && !items.some(item => item.opened || item.previewed);
  if (!items.length && !unread) return null;
  return <div className="sources">
    {unread && <p className="unread-warning"><CircleAlert size={14} />{items.length
      ? t('문서 원문을 확인하지 않고 만든 답입니다. 내용이 실제 규정과 다를 수 있으니 원문을 확인해 주세요.')
      : searched
        ? t('관련 문서를 찾지 못했습니다. 위 내용은 사내 규정에 근거하지 않았을 수 있습니다.')
        : t('근거가 적혀 있지만 실제로 확인한 문서가 없습니다. 내용과 근거를 그대로 믿지 마세요.')}</p>}
    {!!items.length && <>
    <span className="sources-title"><FileText size={14} />{t('참고 문서')}</span>
    <ul>{items.map((item, index) => <li key={index} className={item.opened ? '' : 'muted'}>
      {item.title}{item.location && <span className="loc"> · {item.location}</span>}{item.partial && <span className="loc"> {t('(일부 문단)')}</span>}{!item.opened && !item.previewed && <span className="loc"> {t('(검색 결과)')}</span>}
    </li>)}</ul></>}
  </div>;
}

function ApprovalCards({ user, approvals, onAnswered }) {
  const [busy, setBusy] = useState('');
  async function answer(callId, approved) {
    setBusy(callId);
    try { await api(user, '/api/approvals/' + callId, { method: 'POST', body: { approved } }); } catch { /* 이미 처리됨 */ }
    setBusy('');
    onAnswered();
  }
  return approvals.map(item => <div key={item.call_id} className="panel approval">
    <div><strong><ShieldCheck size={16} /> {t('승인이 필요합니다')} · {item.display_name}</strong>
      {/* 가드레일 경고(⚠로 시작하는 줄)는 따로 띄워 노랑으로 강조한다 */}
      {String(item.reason || '').split('\n').filter(Boolean).map((line, i) => line.startsWith('⚠')
        ? <p key={i} className="approval-warn" role="alert">{line}</p>
        : <p key={i} className="muted">{line}</p>)}
      <code>{JSON.stringify(item.arguments)}</code></div>
    <div className="actions">
      <button className="quiet" disabled={busy === item.call_id} onClick={() => answer(item.call_id, false)}><X size={16} />{t('거절')}</button>
      <button className="primary" disabled={busy === item.call_id} onClick={() => answer(item.call_id, true)}><Check size={16} />{t('승인')}</button>
    </div>
  </div>);
}

// 대화 메시지 목록 (채팅 화면과 읽기 전용 화면이 같이 쓴다)
function ThreadMessages({ messages }) {
  return messages.map((message, index) => <article className={'message ' + message.role} key={index}>
    <span className="message-label">{message.role === 'user' ? t('나') : message.role === 'error' ? t('오류') : message.name}</span>
    {message.attachments?.length > 0 && <div className="attachment-list">{message.attachments.map(file =>
      <span className="attachment-chip" key={file.file_id}><FileText size={15} />{file.filename}</span>
    )}</div>}
    <ToolEvents events={message.events} denial={message.denial} />
    {message.role === 'agent' ? <Formatted text={message.content} /> : <div>{message.content}</div>}
    {message.role === 'agent' && <Sources items={message.sources}
      searched={message.events?.some(event => event.tool_name === 'search_doc')}
      cited={/(^|\n)\s*\**근거\**\s*[:：]/.test(message.content)} />}
  </article>);
}

// 에이전트가 삭제·비활성화됐거나 더 쓸 수 없는 지난 대화: 기록은 보여 주고 이어서 대화하지는 못하게 한다
function ReadOnlyConversation({ thread, agentName, reason, onLeave }) {
  return <>
    <div className="chat-toolbar">
      <span className="agent-picker readonly"><Bot size={17} /><span>{agentName}</span></span>
      <button className="quiet" onClick={onLeave}><Plus size={17} />{t('새 대화')}</button>
    </div>
    <div className="chat-body"><div className="thread"><ThreadMessages messages={thread.messages} /></div></div>
    <div className="compose-area">
      <p className="readonly-note" role="status"><CircleAlert size={15} />{reason} {t('기록만 볼 수 있고, 이어서 대화할 수는 없습니다.')}</p>
    </div>
  </>;
}

function ChatPage({ user, tools, agents, activeId, setActiveId, chatHistory, changeConversation, newConversation, notify, onBusyChange, permissions }) {
  const [input, setInput] = useState('');
  const [sending, setSending] = useState(false);
  const [sentAt, setSentAt] = useState(0);  // 답을 기다리기 시작한 시각 (걸린 시간 표시)
  const [mailBusy, setMailBusy] = useState(false);
  const [approvals, setApprovals] = useState([]);
  const [progress, setProgress] = useState([]);  // 지금 답을 기다리는 요청의 진행 단계 (agent-flow.jsx)
  const [attachments, setAttachments] = useState([]);
  const [uploading, setUploading] = useState(false);
  const fileInput = useRef(null);
  const alive = useRef(true);
  const controller = useRef(new AbortController());
  const chatEnd = useRef(null);
  const usable = [DEFAULT_AGENT, ...agents.filter(agent => agent.status === 'active')];
  const active = usable.find(agent => agent.agent_id === activeId) ?? DEFAULT_AGENT;
  const canParse = tools.some(tool => tool.name === 'parse_doc') &&
    (active.agent_id === null || active.tools?.includes('parse_doc'));
  const busy = sending || uploading || mailBusy;
  const canMail = tools.some(tool => tool.name === 'send_mail') &&
    (active.agent_id === null || active.tools?.includes('send_mail'));
  const conversation = currentConversation(chatHistory, active.agent_id);

  useEffect(() => {
    onBusyChange(busy);
  }, [busy, onBusyChange]);
  useEffect(() => () => {
    alive.current = false;
    controller.current.abort();
    onBusyChange(false);
  }, [onBusyChange]);

  useEffect(() => { chatEnd.current?.scrollIntoView({ block: 'nearest' }); }, [conversation.messages.length, sending, approvals.length]);

  // 답을 기다리는 동안 승인 요청(ASK)이 오는지 1초마다 확인한다
  const pollApprovals = useCallback(async () => {
    try { setApprovals(await api(user, '/api/approvals')); } catch { /* 다음 차례에 다시 */ }
  }, [user]);
  useEffect(() => {
    if (!sending && !mailBusy) { setApprovals([]); return undefined; }
    const timer = setInterval(pollApprovals, 1000);
    return () => clearInterval(timer);
  }, [sending, mailBusy, pollApprovals]);

  function update(fn) { changeConversation(active.agent_id, fn); }

  async function attachFiles(event) {
    const files = Array.from(event.target.files || []);
    event.target.value = '';
    if (!files.length || !canParse || busy) return;
    if (attachments.length + files.length > 5) {
      notify(t('한 번에 파일을 5개까지 첨부할 수 있습니다.'));
      return;
    }
    if (files.some(file => file.size === 0 || file.size > 20 * 1024 * 1024)) {
      notify(t('비어 있지 않은 20MB 이하 파일을 선택해 주세요.'));
      return;
    }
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
    event.preventDefault();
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
      const onEvent = event => {
        if (event.type === 'start') streamSession = event.session_id;
        if (event.type !== 'step' || !alive.current) return;
        steps.push(event);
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
        if (error.status === 404 && conversation.sessionId) update(c => ({ ...c, sessionId: null })); // 서버 재시작 등으로 세션이 사라짐
      }
      update(c => ({ ...c, messages: [...c.messages, { role: 'error', content: error.message }] }));
    } finally {
      if (alive.current) { setSending(false); setProgress([]); }
    }
  }

  return <>
    <div className="chat-toolbar">
      <AgentSelect agents={usable} value={active.agent_id} user={user} disabled={busy} showCatalog={permissions.agents}
        recentIds={recentConversations(chatHistory).map(thread => thread.agentId)}
        onChange={id => { setActiveId(id); setInput(''); setAttachments([]); }} />
      <button className="quiet" disabled={busy} onClick={() => { newConversation(active.agent_id); setInput(''); setAttachments([]); }}><Plus size={17} />{t('새 대화')}</button>
    </div>
    <HiddenDocsNotice count={active.hidden_doc_count} />
    <div className="chat-body">
      {conversation.messages.length ? <div className="thread" aria-live="polite">
        {conversation.messages.map((message, index) => <article className={'message ' + message.role} key={index}>
          <span className="message-label">{message.role === 'user' ? t('나') : message.role === 'error' ? t('오류') : message.name}
            {message.seconds !== undefined && <span className="answer-time" title={t('질문을 보낸 뒤 답이 올 때까지 걸린 시간')}>{tf('{time} 걸림', { time: formatSeconds(message.seconds) })}</span>}</span>
          {message.attachments?.length > 0 && <div className="attachment-list">{message.attachments.map(file =>
            <span className="attachment-chip" key={file.file_id}><FileText size={15} />{file.filename}</span>
          )}</div>}
          {message.role === 'agent' && <ProgressReplay steps={message.progress} />}
          <ToolEvents events={message.events} denial={message.denial} />
          {message.role === 'agent' && savedReports(message.events).length > 0
            ? savedReports(message.events).map(report => <section key={report.report_id} className="saved-report">
              <ReportContent document={report.document} markdown={report.markdown} />
            </section>)
            : message.role === 'agent' ? <Formatted text={message.content} /> : <div>{message.content}</div>}
          {message.role === 'agent' && <DriveFiles events={message.events} />}
          {message.role === 'agent' && permissions['documents.download'] && <DocumentDownloads user={user} documents={documentsFromEvents(message.events)} notify={notify} />}
          {message.role === 'agent' && canMail && conversation.sessionId && message.content && !message.events?.some(event => event.tool_name === 'send_mail') &&
            <MailComposer key={conversation.sessionId + ':' + index} user={user} sessionId={conversation.sessionId} text={message.content} api={api} busy={busy}
              onBusyChange={setMailBusy} onResult={response => notify(response.message, response.status === 'sent' ? 'ok' : response.status === 'simulated' ? 'info' : 'error')} />}
          {message.role === 'agent' && <Sources items={message.sources}
            searched={message.events?.some(event => event.tool_name === 'search_doc')}
            cited={/(^|\n)\s*\**근거\**\s*[:：]/.test(message.content)} />}
        </article>)}
        {sending && (progress.length
          ? <article className="message agent progress-live" aria-busy="true">
            <span className="message-label">{active.name}</span>
            <AgentFlow steps={progress} />
            <div className="pending-line" role="status"><LoaderCircle size={16} className="spin" /> {summarizeFlow(progress)} … <Elapsed since={sentAt} /></div>
          </article>
          : <article className="message agent pending"><LoaderCircle size={16} className="spin" /> {t('답을 만드는 중입니다…')} <Elapsed since={sentAt} /></article>)}
        <ApprovalCards user={user} approvals={approvals} onAnswered={pollApprovals} />
        <div ref={chatEnd} />
      </div> : <div className="welcome">
        {/* 첫 화면: 색 면 + 큰 제목 + 은은한 이펙트 */}
        <section className="welcome-hero">
          <div className="hero-fx" aria-hidden="true"><span className="glow g1" /><span className="glow g2" /><span className="dots" /></div>
          <p className="hero-eyebrow"><Bot size={14} />{active.name}</p>
          <h1>{t('무엇을')}<br /><em>{t('맡겨 볼까요?')}</em></h1>
          <p className="hero-desc">{active.description || t('설명 없음')}</p>
        </section>
        <p className="quick-title">{t('이렇게 시작해 보세요')}</p>
        <div className="quick-grid">
          {quickExamples.map(({ name, icon: Icon, example }) => <button key={name} className="quick" onClick={() => setInput(example)}>
            <span className="quick-head"><span className="quick-icon"><Icon size={17} /></span><strong>{name}</strong><ChevronRight size={15} /></span>
            <span className="quick-example">{example.split('\n')[0]}</span>
          </button>)}
        </div>
      </div>}
    </div>
    <div className="compose-area">
      {attachments.length > 0 && <div className="attachment-list" aria-label={t('첨부된 파일')}>{attachments.map(file =>
        <span className="attachment-chip" key={file.file_id}><FileText size={15} /><span>{file.filename}</span>
          <button type="button" disabled={busy} aria-label={tf('{name} 첨부 제거', { name: file.filename })} onClick={() => setAttachments(previous => previous.filter(item => item.file_id !== file.file_id))}><X size={14} /></button>
        </span>
      )}</div>}
      {uploading && <p role="status" className="attachment-help">{t('파일을 업로드하는 중입니다…')}</p>}
      {permissions['chat.send'] && <><form className="composer" onSubmit={send}>
      <input type="file" ref={fileInput} hidden multiple onChange={attachFiles} aria-label={t('문서 파일 선택')}
        accept=".hwp,.hwpx,.pdf,.docx,.xlsx,.pptx,.html,.htm,.eml,.csv,.tsv,.md,.markdown,.png,.jpg,.jpeg,.tif,.tiff,.gif,.bmp" />
      {permissions['chat.attach'] && <button className="attach-button" type="button" aria-label={t('파일 첨부')} disabled={!canParse || busy || attachments.length >= 5}
        title={t(canParse ? '파일 첨부 · 최대 5개, 각 20MB' : '에이전트에 업로드 문서 읽기 도구를 추가해 주세요.')} onClick={() => fileInput.current.click()}><Paperclip size={20} /></button>}
      <textarea aria-label={t('메시지')} readOnly={sending} rows={2} maxLength={4000} value={input} onChange={event => setInput(event.target.value)}
        placeholder={t('에이전트에게 작업을 요청하세요')}
        onKeyDown={event => {
          if (event.key === 'Enter' && !event.shiftKey && !event.nativeEvent.isComposing && event.keyCode !== 229) {
            event.preventDefault();
            event.currentTarget.form.requestSubmit();
          }
        }} />
      <button className="send" aria-label={t('메시지 보내기')} disabled={(!input.trim() && !attachments.length) || busy}><ArrowUp size={20} /></button>
    </form>{permissions['chat.attach'] && <p className="footnote">{t(canParse ? '문서·이미지 첨부 가능 · 파일당 20MB, 최대 5개' : '파일을 읽으려면 에이전트에 업로드 문서 읽기 도구를 추가하세요.')}</p>}</>}</div>
  </>;
}

// ── 에이전트 만들기 ─────────────────────────────────────────

function CreatePage({ user, tools, docs, draft, setDraft, onCreated, notify, permissions }) {
  const [brief, setBrief] = useState('');
  const [drafting, setDrafting] = useState(false);
  const [saving, setSaving] = useState(false);
  const [info, setInfo] = useState('');
  const [missing, setMissing] = useState([]);
  const [pendingReview, setPendingReview] = useState(null);  // 가드레일 HITL: 사유를 기다리는 저장

  async function makeDraft(event) {
    event.preventDefault();
    if (!brief.trim() || drafting) return;
    setDrafting(true); setInfo(''); setMissing([]);
    try {
      const d = await api(user, '/api/agents/draft', { method: 'POST', body: { description: brief.trim() } });
      setDraft({ value: { name: d.name, description: d.description, system_prompt: d.system_prompt, tools: d.tools }, suggested: d.suggested_tools || [], version: Date.now() });
      const notes = [];
      if (d.source === 'fallback') notes.push(t('LLM 답을 쓸 수 없어 기본 초안을 만들었습니다. 내용을 직접 다듬어 주세요.'));
      if (d.dropped_tools.length) notes.push(tf('등록되지 않은 도구는 뺐습니다: {tools}', { tools: d.dropped_tools.join(', ') }));
      setInfo(notes.join(' '));
      setMissing(d.missing || []);
    } catch (error) {
      notify(error.message);
    } finally {
      setDrafting(false);
    }
  }

  async function save(value) {
    setSaving(true);
    try {
      const agent = await api(user, '/api/agents', { method: 'POST', body: value });
      setDraft(null); setBrief(''); setInfo(''); setMissing([]); setPendingReview(null);
      onCreated(agent);
    } catch (error) {
      const review = reviewOf(error);
      if (review) setPendingReview({ value, review });  // 막지 않고 사람에게 되묻는다
      else notify(error.message);
    } finally {
      setSaving(false);
    }
  }

  return <>
    {(permissions['create.draft'] || permissions['create.save']) && <form className="panel editor" onSubmit={permissions['create.draft'] ? makeDraft : event => event.preventDefault()}>
      {permissions['create.draft'] && <label>{t('어떤 에이전트가 필요한가요?')}<textarea rows={4} value={brief} maxLength={1200} onChange={event => setBrief(event.target.value)} placeholder={t('예: 회의 메모를 요약하고 후속 작업을 체크리스트로 정리하는 에이전트를 만들어 줘.')} /></label>}
      <div className="actions">
        {permissions['create.save'] && <button type="button" className="quiet" onClick={() => { setDraft({ value: blank, version: Date.now() }); setInfo(''); }}>{t('직접 입력')}</button>}
        {permissions['create.draft'] && <button className="primary" disabled={!brief.trim() || drafting}>{drafting ? <LoaderCircle size={16} className="spin" /> : <Sparkles size={16} />}{t(drafting ? 'LLM이 초안을 만드는 중… (20~40초)' : '초안 생성')}</button>}
      </div>
    </form>}
    {info && <p className="notice" role="status">{info}</p>}
    {missing.length > 0 && <div className="missing-tools" role="status">
      <strong>{t('등록된 도구로는 아직 할 수 없는 일')}</strong>
      <ul>{missing.map(item => <li key={item}>{item}</li>)}</ul>
      <p className="muted">{t('이 일은 에이전트가 할 수 없다고 안내합니다. 필요하면 관리자에게 도구 등록을 요청하세요.')}</p>
    </div>}
    {draft && permissions['create.save'] && <><h2>{t('에이전트 설정')}</h2><p className="muted">{t('저장하면 개인용으로 만들어집니다. 부서·전사 공유는 저장 후 상사 승인을 받아야 합니다.')}</p>
      <AgentEditor key={draft.version} draft={draft.value} suggested={draft.suggested || []} tools={tools} docs={docs} onSave={save} submitLabel={t('에이전트 저장')} busy={saving} />
      <ReviewGate key={pendingReview ? JSON.stringify(pendingReview.review) : 'none'} pending={pendingReview} busy={saving}
        onEdit={() => setPendingReview(null)} onConfirm={reason => save({ ...pendingReview.value, review_reason: reason })} /></>}
  </>;
}

// ── 에이전트 관리 ───────────────────────────────────────────

function ShareForm({ agent, onRequest, onWorkflow }) {
  const [scope, setScope] = useState(agent.scope === 'dept' ? 'company' : 'dept');
  const [comment, setComment] = useState('');
  return <form className="share-form" onSubmit={event => { event.preventDefault(); onRequest(scope, comment.trim()); }}>
    <select value={scope} onChange={event => setScope(event.target.value)} aria-label={t('공유 범위')}>
      {agent.scope === 'personal' && <option value="dept">{t('부서 공유')}</option>}
      <option value="company">{t('전사 공유')}</option>
    </select>
    <input value={comment} maxLength={1000} onChange={event => setComment(event.target.value)}
      required={agent.prompt_review?.level === 'caution'}
      placeholder={agent.prompt_review?.level === 'caution' ? t('요청 사유 (필수 · 역할 지시에 검토 표시가 있음)') : t('요청 사유 (선택)')} />
    <button className="quiet"><Share2 size={16} />{inLang('공유 요청', 'Request share')}</button>
    <button type="button" className="quiet" onClick={onWorkflow}><Workflow size={16} />Workflow</button>
  </form>;
}

function AgentsPage({ user, agents, tools, docs, editingId, setEditingId, refresh, openChat, openWorkflow, requestWorkflows, onCopied, notify, permissions }) {
  const [query, setQuery] = useState('');
  const [mineOnly, setMineOnly] = useState(false);
  const [saving, setSaving] = useState(false);
  const [pendingReview, setPendingReview] = useState(null);  // 가드레일 HITL: 사유를 기다리는 저장
  const [copyDraft, setCopyDraft] = useState(null);
  const [copying, setCopying] = useState(false);
  const filtered = agents
    .filter(agent => !mineOnly || agent.owner_user_id === user)
    .filter(({ name, description }) => (name + ' ' + description).toLowerCase().includes(query.trim().toLowerCase()));
  const editing = agents.find(agent => agent.agent_id === editingId);
  const canShare = editing && permissions['agents.share'] && editing.can_request_share;
  const canCopy = editing?.can_copy && permissions['create.save'];

  async function run(path, options, message) {
    try {
      await api(user, path, options);
      notify(message, 'ok');
    } catch (error) {
      notify(error.message);
    }
    await refresh();
  }

  async function save(value) {
    setSaving(true);
    const body = { ...value };
    // 고정 문서를 건드리지 않았으면 보내지 않는다 (내가 못 보게 된 고정 문서가 저장하면서 빠지지 않게)
    if ((value.doc_ids ?? []).join() === pinnedIds(editing).join()) delete body.doc_ids;
    try {
      await api(user, '/api/agents/' + editing.agent_id, { method: 'PATCH', body });
      setPendingReview(null);
      notify(t('변경사항을 저장했습니다. 변경된 설정은 새 대화에서 테스트해 주세요'), 'ok');
      await refresh();
    } catch (error) {
      const review = reviewOf(error);
      if (review) setPendingReview({ value, review });  // 막지 않고 사람에게 되묻는다
      else { notify(error.message); await refresh(); }
    } finally {
      setSaving(false);
    }
  }

  async function copy(event) {
    event.preventDefault();
    const name = copyDraft?.name.trim();
    if (!canCopy || !name || copying || copyDraft.source !== editing.agent_id) return;
    setCopying(true);
    try {
      const duplicate = await api(user, `/api/agents/${encodeURIComponent(editing.agent_id)}/copy`, {
        method: 'POST', body: { name },
      });
      setCopyDraft(null);
      setQuery('');
      onCopied(duplicate);
    } catch (error) {
      notify(error.message);
    } finally {
      setCopying(false);
    }
  }

  return <>
    <div className="section-heading">
      <label className="search"><Search size={18} /><input aria-label={t('에이전트 검색')} placeholder={t('에이전트 검색')} value={query} onChange={event => setQuery(event.target.value)} /></label>
      <label className="check"><input type="checkbox" checked={mineOnly} onChange={event => setMineOnly(event.target.checked)} />{t('내가 만든 것만')}</label>
    </div>
    <div className="agent-list">{filtered.map(agent => <button className={'panel agent-card ' + (agent.agent_id === editingId ? 'selected' : '')}
      key={agent.agent_id} disabled={copying} onClick={() => { setCopyDraft(null); setEditingId(agent.agent_id); }}>
      {agent.is_workflow ? <Workflow size={20} aria-label={t('워크플로')} /> : <Bot size={20} />}<span><strong>{agent.name}</strong><small>{agent.description || t('설명 없음')}</small>
        <span className="badges"><Badge tone={agent.scope}>{t(SCOPE[agent.scope])}</Badge>{agent.status !== 'active' && <Badge tone="off">{t(STATUS[agent.status])}</Badge>}
          {agent.pending_share_scope && <Badge tone="wait">{tf('{scope} 승인 대기', { scope: t(SCOPE[agent.pending_share_scope]) })}</Badge>}
          {(agent.docs?.length > 0 || agent.hidden_doc_count > 0) && <Badge>{tf('문서 {n}개 · 필요 {grade}등급', { n: (agent.docs?.length ?? 0) + (agent.hidden_doc_count ?? 0), grade: agent.required_grade })}</Badge>}
          {agent.owner_user_id !== user && <Badge>{tf('만든 사람 {owner}', { owner: agent.owner_user_id })}</Badge>}</span></span><ChevronRight size={16} />
    </button>)}{!filtered.length && <p className="muted">{t('볼 수 있는 에이전트가 없습니다. 에이전트 만들기에서 시작하세요.')}</p>}</div>

    {editing && <>
      <div className="section-heading"><h2>{editing.name}</h2>
        <div className="actions wrap">
          {!canShare && <button type="button" className="quiet" onClick={() => openWorkflow(editing)}><Workflow size={16} />Workflow</button>}
          {canCopy && <button type="button" className="quiet" disabled={copying} onClick={() => {
            const suffix = ' (복사본)';
            setCopyDraft({ source: editing.agent_id, name: editing.name.slice(0, 100 - suffix.length).trimEnd() + suffix });
          }}><Copy size={16} />{t('내 에이전트로 복사')}</button>}
          {permissions['agents.run'] && permissions.chat && editing.status === 'active' && <button className="quiet" onClick={() => openChat(editing.agent_id)}><MessageSquare size={16} />{t('이 에이전트로 작업')}</button>}
          {permissions['agents.unshare'] && editing.can_unshare && <button className="quiet" onClick={() => run(`/api/agents/${editing.agent_id}/unshare`, { method: 'POST' }, t('공유를 해제했습니다. 이제 수정할 수 있습니다.'))}><Undo2 size={16} />{t('공유 해제')}</button>}
          {permissions['agents.disable'] && editing.can_disable && <button className="quiet" onClick={() => run(`/api/agents/${editing.agent_id}/disable`, { method: 'POST' }, t('비활성화했습니다.'))}><PowerOff size={16} />{t('비활성화')}</button>}
          {permissions['agents.enable'] && editing.can_enable && <button className="quiet" onClick={() => run(`/api/agents/${editing.agent_id}/enable`, { method: 'POST' }, t('다시 활성화했습니다.'))}><Power size={16} />{t('활성화')}</button>}
          {permissions['agents.delete'] && editing.can_delete && <button className="quiet danger" onClick={() => {
            if (confirm(tf("'{name}' 에이전트를 삭제할까요? 되돌릴 수 없습니다.", { name: editing.name }))) run('/api/agents/' + editing.agent_id, { method: 'DELETE' }, t('삭제했습니다.'));
          }}><Trash2 size={16} />{t('삭제')}</button>}
        </div>
      </div>
      {canCopy && copyDraft?.source === editing.agent_id && <form className="panel workflow-save-bar" onSubmit={copy}>
        <label>{t('새 개인 에이전트 이름')}
          <input required maxLength={100} value={copyDraft.name} disabled={copying}
            onChange={event => setCopyDraft({ ...copyDraft, name: event.target.value })} />
        </label>
        <button type="submit" className="primary" disabled={copying || !copyDraft.name.trim()}>{t(copying ? '복사 중…' : '복사해서 만들기')}</button>
        <button type="button" className="quiet" disabled={copying} onClick={() => setCopyDraft(null)}>{t('취소')}</button>
      </form>}
      {canShare && <ShareForm key={editing.agent_id + editing.scope} agent={editing} onWorkflow={() => openWorkflow(editing)} onRequest={(scope, comment) =>
        run(`/api/agents/${editing.agent_id}/share-requests`, { method: 'POST', body: { scope, comment } }, t('공유 요청을 보냈습니다. 바로 위 관리자가 승인하면 공유됩니다.'))} />}
      {editing.workflow_id &&
        <AgentWorkflowMembers key={editing.agent_id} agent={editing} tools={tools} request={requestWorkflows}
          canEdit={editing.owner_user_id === user && editing.can_edit && permissions['agents.edit']} Editor={AgentEditor}
          refresh={refresh} />}
      {!editing.workflow_id && <>
          {!editing.can_edit && <p className="notice lock"><Lock size={15} />{t(lockReason(editing, user))}</p>}
          {!pendingReview && <PromptReview review={editing.prompt_review} />}
          <HiddenDocsNotice count={editing.hidden_doc_count} />
          <AgentEditor key={editing.agent_id + JSON.stringify(editing)} draft={editing} tools={tools} docs={docs} onSave={save}
            submitLabel={t('변경사항 저장')} disabled={!editing.can_edit || !permissions['agents.edit']} busy={saving} />
          <ReviewGate key={pendingReview ? JSON.stringify(pendingReview.review) : 'none'} pending={pendingReview} busy={saving}
            onEdit={() => setPendingReview(null)} onConfirm={reason => save({ ...pendingReview.value, review_reason: reason })} />
        </>}
    </>}
  </>;
}

// ── 공유 요청 ───────────────────────────────────────────────

// ── 시나리오 템플릿 ─────────────────────────────────────────
// 관리자가 만든 템플릿을 골라 내 에이전트로 시작한다. 툴이 아직 없는 템플릿은 '준비 중'.

const emptyTemplate = { ...blank, example: '' };

function TemplatesPage({ user, me, tools, setDraft, notify, canUse, onUse }) {
  const [items, setItems] = useState([]);
  const [editing, setEditing] = useState(null); // null | 'new' | 템플릿
  const [busy, setBusy] = useState(false);
  const isAdmin = me?.roles.includes('admin');
  const label = name => tools.find(tool => tool.name === name)?.display_name ?? name;

  const refresh = useCallback(async () => {
    try { setItems(await api(user, '/api/templates')); } catch (error) { notify(error.message); }
  }, [user, notify]);
  useEffect(() => { refresh(); setEditing(null); }, [refresh]);

  function use(template) {
    setDraft({ value: { name: template.name, description: template.description, system_prompt: template.system_prompt, tools: template.tools }, version: Date.now() });
    onUse();
  }

  async function save(value) {
    setBusy(true);
    const body = { name: value.name, description: value.description, system_prompt: value.system_prompt, tools: value.tools, example: (value.example ?? '').trim() };
    try {
      if (editing === 'new') await api(user, '/api/templates', { method: 'POST', body });
      else await api(user, '/api/templates/' + editing.template_id, { method: 'PATCH', body });
      setEditing(null); await refresh(); notify(tf("'{name}' 템플릿을 저장했습니다.", { name: body.name }), 'ok');
    } catch (error) { notify(error.message); } finally { setBusy(false); }
  }

  async function remove(template) {
    if (!confirm(tf("'{name}' 템플릿을 지울까요? 이미 이 템플릿으로 만든 에이전트는 그대로 남습니다.", { name: template.name }))) return;
    try { await api(user, '/api/templates/' + template.template_id, { method: 'DELETE' }); await refresh(); }
    catch (error) { notify(error.message); }
  }

  if (editing) return <>
    <h2>{t(editing === 'new' ? '새 템플릿' : '템플릿 수정')}</h2>
    <p className="muted">{t('화면에서 만든 템플릿은 등록된 도구만 넣을 수 있습니다. 서버를 다시 켜면 기본 템플릿(config/agent_templates.yaml)으로 돌아갑니다.')}</p>
    <AgentEditor key={editing === 'new' ? 'new' : editing.template_id} draft={editing === 'new' ? emptyTemplate : editing}
      tools={tools} onSave={save} submitLabel={t('템플릿 저장')} busy={busy} withExample onCancel={() => setEditing(null)} />
  </>;

  return <>
    {isAdmin && <div className="actions start"><button className="primary" onClick={() => setEditing('new')}><Plus size={16} />{t('새 템플릿')}</button></div>}
    <div className="template-grid">{items.map(template => <article className={'panel template' + (template.available ? '' : ' unavailable')} key={template.template_id}>
      <div className="template-head">
        <div className="hero-icon small"><LayoutTemplate size={21} /></div>
        {!template.available && <Badge tone="wait">{t(template.restricted_tool_count ? '비활성 도구 포함' : '준비 중')}</Badge>}
      </div>
      <h2>{template.name}</h2><p>{template.description}</p>
      {template.example && <p className="template-example">{t('예:')} {template.example}</p>}
      <div className="tool-tags">{template.tools.map(name => <span key={name} className={template.missing_tools.includes(name) ? 'missing' : ''}>
        {template.missing_tools.includes(name) ? name + ' ' + t('(없음)') : label(name)}</span>)}</div>
      <div className="actions">
        {isAdmin && <>
          <button className="quiet" title={t('수정')} onClick={() => setEditing(template)}><Pencil size={15} />{t('수정')}</button>
          <button className="quiet danger" title={t('삭제')} onClick={() => remove(template)}><Trash2 size={15} />{t('삭제')}</button>
        </>}
        {canUse && <button className="primary" disabled={!template.available} onClick={() => use(template)}><Plus size={16} />
          {t(template.available ? '템플릿 사용' : template.restricted_tool_count ? '비활성 도구 포함' : '도구 준비 중')}
        </button>}
      </div>
    </article>)}</div>
    {!items.length && <p className="muted">{t('등록된 템플릿이 없습니다.')}</p>}
  </>;
}

function SharesPage({ user, notify, refreshAgents, permissions, surface = 'shares', admin = false }) {
  const [items, setItems] = useState([]);
  const [comments, setComments] = useState({});
  const [processing, setProcessing] = useState(null);
  const [historyFilter, setHistoryFilter] = useState('');
  const load = useCallback(async () => {
    try { setItems(await api(user, admin ? '/api/admin/share-requests' : '/api/share-requests?surface=' + surface)); }
    catch (error) { notify(error.message); }
  }, [user, notify, surface, permissions, admin]);
  useEffect(() => { load(); }, [load]);

  async function decide(id, approve) {
    setProcessing(id);
    try {
      await api(user, `/api/share-requests/${id}/${approve ? 'approve' : 'reject'}?surface=${surface}`, { method: 'POST', body: { comment: comments[id] ?? '' } });
      notify(t(approve ? '승인했습니다.' : '반려했습니다.'), 'ok');
    } catch (error) { notify(error.message); }
    await load();
    if (!admin) await refreshAgents();
    setProcessing(null);
  }

  const canApprove = admin || permissions[surface + '.approve'];
  const canReject = admin || permissions[surface + '.reject'];
  function renderRequests(title, entries, received) {
    return <section className="permission-requests">
    <h2>{title}</h2>
    {entries.length ? <ul className="request-log">{entries.map(item => <li key={item.request_id} className="panel">
      <strong>{item.agent_name}</strong> <Badge tone={item.status === 'approved' ? 'ok' : item.status === 'rejected' ? 'off' : 'wait'}>{t(SCOPE[item.requested_scope])} · {inLang(REQUEST_STATUS[item.status], REQUEST_STATUS_EN[item.status])}</Badge>
      <p className="muted">{tf('요청 {requester} → 승인자 {approver}', { requester: item.requester_id, approver: item.approver_id })}{item.decided_by ? ` · ${tf('처리 {by}', { by: item.decided_by })}` : ''}{item.decision_comment ? ` · "${item.decision_comment}"` : ''}</p>
      {admin && <p className="muted">{tf(item.decided_at ? '처리 {date}' : '요청 {date}', { date: new Date(item.decided_at ?? item.requested_at)
        .toLocaleString('ko-KR', { timeZone: 'Asia/Seoul' }) })}</p>}
      {item.comment && <p>{item.comment}</p>}
      <PromptReview review={item.prompt_review} title="공유할 에이전트의 역할 지시 검토" />
      {received && item.can_decide && (canApprove || canReject) && <div className="request-actions">
        <input aria-label={t('처리 의견')} placeholder={t('의견 (선택)')} maxLength={1000} value={comments[item.request_id] ?? ''} onChange={event => setComments(previous => ({ ...previous, [item.request_id]: event.target.value }))} />
        {canReject && <button className="quiet" disabled={processing !== null} onClick={() => decide(item.request_id, false)}><X size={16} />{t('반려')}</button>}
        {canApprove && <button className="primary" disabled={processing !== null} onClick={() => decide(item.request_id, true)}><Check size={16} />{t('승인')}</button>}
      </div>}
    </li>)}</ul> : <p className="muted">{t('내역이 없습니다.')}</p>}
    </section>;
  }
  if (admin) {
    const pending = items.filter(item => item.status === 'pending');
    const history = items.filter(item => item.status !== 'pending' && (!historyFilter || item.status === historyFilter))
      .sort((a, b) => Date.parse(b.decided_at ?? b.requested_at) - Date.parse(a.decided_at ?? a.requested_at));
    return <>
      {renderRequests(tf('승인 대기 ({n})', { n: pending.length }), pending, true)}
      <div className="admin-share-history">
        <div className="members-filters">
          <label>{t('처리 결과')} <select value={historyFilter} onChange={event => setHistoryFilter(event.target.value)}>
            <option value="">{t('승인·반려 전체')}</option><option value="approved">{t('승인만')}</option><option value="rejected">{t('반려만')}</option>
          </select></label>
        </div>
        {renderRequests(t('처리 이력'), history, false)}
      </div>
    </>;
  }
  return <>
    {permissions[surface + '.received'] && renderRequests(t('받은 요청'), items.filter(item => item.approver_id === user), true)}
    {permissions[surface + '.sent'] && renderRequests(t('보낸 요청'), items.filter(item => item.requester_id === user), false)}
  </>;
}

// ── 앱 ─────────────────────────────────────────────────────

function App({ session, theme, setTheme }) {
  const [chatBusy, setChatBusy] = useState(false);
  const [requestedPage, setRequestedPage] = useState(currentPage);
  const [user, setUser] = useState(() => session?.userId ?? readUser());
  const [users, setUsers] = useState([]);
  const [me, setMe] = useState(null);
  const [tools, setTools] = useState([]);
  const [agentDocs, setAgentDocs] = useState([]);  // 에이전트에 고정할 수 있는 문서 (내가 볼 수 있는 문서)
  const [workflow, setWorkflow] = useState(null);
  const [createMode, setCreateMode] = useState('');
  const [workflowPaletteHost, setWorkflowPaletteHost] = useState(null);
  const [agents, setAgents] = useState([]);
  const [activeId, setActiveId] = useState(null);
  const [editingId, setEditingId] = useState(null);
  const [draft, setDraft] = useState(null);
  const [chatHistory, setChatHistory] = useState(emptyChatHistory);
  // 왼쪽 메뉴 접기: 이 브라우저에만 기억한다 (저장이 막혀 있으면 펼친 채로 시작)
  const [navCollapsed, setNavCollapsed] = useState(() => { try { return localStorage.getItem(NAV_KEY) === '1'; } catch { return false; } });
  function toggleNav() {
    setNavCollapsed(previous => {
      try { localStorage.setItem(NAV_KEY, previous ? '0' : '1'); } catch { /* 저장 못 해도 화면은 바뀜 */ }
      return !previous;
    });
  }
  const [deletingThread, setDeletingThread] = useState('');
  const [chatView, setChatView] = useState(0);
  const [viewingId, setViewingId] = useState(null);  // 읽기 전용으로 연 지난 대화
  const [notice, setNotice] = useState(null);
  const [unread, setUnread] = useState(0);  // 알림함의 안 읽은 알림 수 (메뉴 배지)
  const [grants, setGrants] = useState(null);
  const profileReady = me?.user_id === user;
  const isAdmin = profileReady && me.roles.includes('admin');
  const profilePosition = me?.attributes?.position?.trim() || t('직급 미등록');
  const permissions = grants?.user === user ? grants.rules : null;
  const developerReturnPage = useRef('chat');
  const developerMode = profileReady && !isAdmin && workflow !== null && requestedPage === developerPage.id;
  const editingWorkflow = developerMode;
  const accessibleRoutes = profileReady ? (isAdmin ? adminNavigation : navigation.filter(item => permissions?.[item.id])) : [];
  const route = developerMode ? developerPage : accessibleRoutes.find(({ id }) => id === requestedPage) ?? accessibleRoutes[0];
  const returnPage = accessibleRoutes.some(item => item.id === developerReturnPage.current)
    ? developerReturnPage.current : accessibleRoutes[0]?.id ?? 'chat';
  const page = route?.id;

  const notify = useCallback((text, tone = 'error') => setNotice(text ? { text, tone } : null), []);

  const refreshAgents = useCallback(async signal => {
    try {
      const items = await api(user, '/api/agents', { signal });
      if (!signal?.aborted) setAgents(items);
    } catch (error) {
      if (!signal?.aborted) notify(error.message);
    }
  }, [user, notify]);
  const loadKnowledge = useCallback(() => api(user, '/api/knowledge/docs'), [user]);
  const adminKnowledge = useCallback((path = '', options) => api(user, '/api/admin/knowledge/docs' + path, options), [user]);
  const adminPermissions = useCallback((path = '', options) => api(user, '/api/admin/page-permissions' + path, options), [user]);
  const adminMembers = useCallback((path = '', options) => api(user, '/api/admin/members' + path, options), [user]);
  const adminAgents = useCallback((path = '', options) => api(user, '/api/admin/agents' + path, options), [user]);
  const adminTools = useCallback((path = '', options) => api(user, '/api/admin/tools' + path, options), [user]);
  const adminAgentStatus = useCallback((id, enabled) =>
    api(user, `/api/agents/${encodeURIComponent(id)}/${enabled ? 'enable' : 'disable'}`, { method: 'POST' }), [user]);
  const loadDepartments = useCallback(() => api(user, '/api/admin/departments'), [user]);
  const requestWorkflows = useCallback((path = '', options) => api(user, '/api/workflows' + path, options), [user]);
  const workflowOpening = useRef(0);

  async function openWorkflow(agent) {
    const opening = ++workflowOpening.current;
    try {
      const record = agent?.workflow_id ? await requestWorkflows('/for-agent/' + encodeURIComponent(agent.agent_id)) : null;
      if (opening !== workflowOpening.current) return;
      const graph = record ? restoreWorkflow(record.graph) : agent ? workflowFromAgent(agent, tools) : initialWorkflow();
      developerReturnPage.current = agent ? 'agents' : 'create';
      setWorkflow(makeWorkflowDraft(graph, {
        id: agent?.workflow_id ?? null, name: record?.name ?? agent?.name ?? '',
        version: record?.version ?? null, published: record?.published_release_no ?? null,
        targetAgent: agent?.agent_id ?? null,
        readOnly: agent ? !(agent.can_edit && agent.owner_user_id === user && permissions?.['agents.edit']) : !permissions?.['create.save'],
      }));
      location.hash = developerPage.id;
    } catch (error) {
      if (opening === workflowOpening.current) notify(error.message);
    }
  }

  function openAgentCopy(agent) {
    setAgents(previous => [...previous.filter(item => item.agent_id !== agent.agent_id), agent]);
    setEditingId(agent.agent_id);
    notify(tf("'{name}'을(를) 개인 에이전트로 만들었습니다.", { name: agent.name }), 'ok');
    if (agent.workflow_id && permissions?.['agents.edit']) openWorkflow(agent);
  }
  const loadActivity = useCallback(query => api(user, '/api/admin/activity-logs?' + query), [user]);
  const loadDashboard = useCallback(signal => api(user, '/api/admin/activity-logs/summary', { signal }), [user]);

  useEffect(() => {
    if (!profileReady || isAdmin) return;
    let current = true;
    const refresh = () => api(user, '/api/page-permissions')
      .then(rules => { if (current) setGrants(previous =>
        previous?.user === user && JSON.stringify(previous.rules) === JSON.stringify(rules) ? previous : { user, rules }); })
      .catch(error => { if (current) { setGrants(null); notify(error.message); } });
    refresh();
    const interval = setInterval(refresh, 30000);
    return () => { current = false; clearInterval(interval); };
  }, [user, profileReady, isAdmin, notify]);

  useEffect(() => {
    if (session) return;  // 로그인 모드에서는 사용자 목록을 열 수 없다
    api(user, '/api/dev/users').then(setUsers).catch(error => notify(error.message));
  }, []); // eslint-disable-line react-hooks/exhaustive-deps

  useEffect(() => {
    if (!session) try { localStorage.setItem(userKey, user); } catch { /* 저장 못 해도 동작 */ }
    let current = true;
    setMe(null);
    setGrants(null);
    setWorkflow(null);
    setCreateMode('');
    workflowOpening.current += 1;
    setTools([]); setAgentDocs([]); setAgents([]);
    setChatHistory(emptyChatHistory()); setActiveId(null); setEditingId(null); setNotice(null); setViewingId(null);
    const refreshProfile = () => api(user, '/api/me').then(profile => { if (current) setMe(profile); })
      .catch(error => { if (current) notify(error.message); });
    refreshProfile();
    window.addEventListener('focus', refreshProfile);
    // 서버에 저장된 내 대화 목록 (STORE=db 면 나갔다 와도, 서버를 다시 켜도 남아 있다)
    api(user, '/api/chat/sessions')
      .then(list => { if (current) setChatHistory(previous => addSavedConversations(previous, list)); })
      .catch(() => { /* 목록을 못 받아도 새 대화는 할 수 있다 */ });
    return () => { current = false; window.removeEventListener('focus', refreshProfile); };
  }, [user]); // eslint-disable-line react-hooks/exhaustive-deps

  useEffect(() => {
    if (!page || isAdmin) return;
    const controller = new AbortController();
    const reload = () => {
      api(user, '/api/tools', { signal: controller.signal }).then(items => {
        if (!controller.signal.aborted) setTools(items);
      }).catch(() => {});
      api(user, '/api/agent-docs', { signal: controller.signal }).then(items => {
        if (!controller.signal.aborted) setAgentDocs(items);
      }).catch(() => {});
    };
    reload();
    window.addEventListener('focus', reload);
    return () => {
      controller.abort();
      window.removeEventListener('focus', reload);
    };
  }, [user, page, isAdmin]);

  useEffect(() => {
    if (page !== 'agents' && page !== 'chat' && !developerMode) return;
    const controller = new AbortController();
    const reload = () => refreshAgents(controller.signal);
    reload();
    window.addEventListener('focus', reload);
    return () => {
      controller.abort();
      window.removeEventListener('focus', reload);
    };
  }, [page, refreshAgents, developerMode]);

  // 안 읽은 알림 수: 화면을 옮길 때와 30초마다 다시 센다 (채팅에서 알림을 보낸 뒤에도 바로 보이게)
  useEffect(() => {
    let current = true;
    // 배지는 뒤에서 도는 조회라 실패해도 로그인 화면으로 보내지 않는다 (request 는 auth-expired 를 보내지 않음)
    const count = () => request(user, '/inbox/unread-count')
      .then(data => { if (current) setUnread(data.unread ?? 0); }).catch(() => { /* 못 세도 메뉴는 그대로 */ });
    if (!permissions?.['inbox.alerts']) return;
    count();
    const timer = setInterval(count, 30000);
    return () => { current = false; clearInterval(timer); };
  }, [user, page, chatBusy, permissions]);

  useEffect(() => {
    const updatePage = () => {
      const next = currentPage();
      setRequestedPage(next);
      setNotice(null);
      if (next !== 'chat') setViewingId(null);
      if (next !== 'create') setCreateMode('');
      if (next !== developerPage.id) {
        setWorkflow(null);
        workflowOpening.current += 1;
      }
    };
    addEventListener('hashchange', updatePage);
    return () => removeEventListener('hashchange', updatePage);
  }, []);

  function openChat(id) { setActiveId(id); location.hash = 'chat'; }

  function changeConversation(agentId, change) {
    setChatHistory(previous => updateConversation(previous, agentId, change));
  }

  function newConversation(agentId) {
    if (chatBusy) return;
    setViewingId(null);
    setChatHistory(previous => startNewConversation(previous, agentId));
    setChatView(previous => previous + 1);
  }

  // 대화 지우기: 서버 기록까지 지운다 (그 대화로 만든 문서·알림은 남음). 서버에 없는 대화는 화면에서만 뺀다.
  async function deleteConversation(thread) {
    if (chatBusy || deletingThread) return;
    if (!confirm(tf('"{title}" 대화를 지울까요?\n지운 대화는 되돌릴 수 없습니다. 이 대화로 만든 문서와 알림은 남습니다.', { title: t(conversationTitle(thread)) }))) return;
    setDeletingThread(thread.id);
    try {
      if (thread.sessionId) {
        try {
          await api(user, `/api/chat/sessions/${encodeURIComponent(thread.sessionId)}`, { method: 'DELETE' });
        } catch (error) {
          if (error.status !== 404) throw error;  // 서버에 이미 없으면 화면에서만 뺀다
        }
      }
      const wasOpen = viewingId === thread.id || currentConversation(chatHistory, thread.agentId).id === thread.id;
      setChatHistory(previous => removeConversation(previous, thread.id));
      if (wasOpen) { setViewingId(null); setChatView(previous => previous + 1); }
      notify(t('대화를 지웠습니다.'), 'ok');
    } catch (error) {
      notify(error.message);
    } finally {
      setDeletingThread('');
    }
  }

  async function openSavedConversation(thread) {
    if (chatBusy) return;
    const agent = agents.find(item => item.agent_id === thread.agentId);
    const usable = thread.agentId === null || agent?.status === 'active';
    if (thread.saved) {  // 서버에만 있는 대화: 본문을 불러온다
      try {
        const turns = await api(user, `/api/chat/sessions/${encodeURIComponent(thread.sessionId)}/turns`);
        const name = thread.agentId === null ? DEFAULT_AGENT.name : agent?.name ?? t('사용할 수 없는 에이전트');
        setChatHistory(previous => loadConversation(previous, thread.id, turnsToMessages(turns, name)));
      } catch (error) {
        notify(error.message);
        return;
      }
    }
    if (!usable) {  // 에이전트를 더 쓸 수 없으면 기록만 보여 준다
      setViewingId(thread.id);
      location.hash = 'chat';
      return;
    }
    setViewingId(null);
    setChatHistory(previous => openConversation(previous, thread.id));
    setChatView(previous => previous + 1);
    setActiveId(thread.agentId);
    location.hash = 'chat';
  }

  const recent = recentConversations(chatHistory);
  const viewing = viewingId ? chatHistory.threads[viewingId] : null;
  const viewingAgent = viewing && agents.find(item => item.agent_id === viewing.agentId);
  const currentThreadId = viewing ? viewing.id : currentConversation(chatHistory, activeId).id;

  const layout = developerMode ? ' workflow-edit-shell' : navCollapsed ? ' nav-collapsed' : '';
  const navLabel = t(navCollapsed ? '메뉴 펼치기' : '메뉴 접기');
  return <div className={'shell' + layout} style={{ '--accent': route?.color }}>
    {editingWorkflow && <aside className="workflow-sidebar" ref={setWorkflowPaletteHost} />}
    {!developerMode && <aside className="sidebar">
      <div className="sidebar-heading"><span><strong>Agent Argus</strong><small>{t('사내 업무 에이전트')}</small></span>
        <button type="button" className="nav-toggle" onClick={toggleNav} aria-expanded={!navCollapsed}
          aria-label={navLabel} title={navLabel}>
          {navCollapsed ? <PanelLeftOpen size={17} /> : <PanelLeftClose size={17} />}</button></div>
      <nav aria-label={t(isAdmin ? '관리자 메뉴' : '사용자 메뉴')}>{accessibleRoutes.map(({ id, name, detail, icon: Icon, color }) => <a key={id} href={'#' + id} aria-current={page === id ? 'page' : undefined} style={{ '--item-accent': color }} title={navCollapsed ? t(name) : undefined}>
        <span className="nav-icon"><Icon size={19} /></span><span><strong>{t(name)}</strong><small>{t(detail)}</small></span>
        {id === 'inbox' && permissions?.['inbox.alerts'] && unread > 0 && <span className="nav-count" aria-label={tf('안 읽은 알림 {n}개', { n: unread })}>{unread > 99 ? '99+' : unread}</span>}
        <ChevronRight size={15} className="nav-chevron" />
      </a>)}</nav>
      {permissions?.chat && <section className="sidebar-history" aria-label={t('최근 대화')}>
        <h2>{t('최근 대화')}</h2>
        {!recent.length && <p className="history-empty">{t('시작한 대화가 여기에 표시됩니다.')}</p>}
        {recent.map(thread => {
          const title = t(conversationTitle(thread));
          const agentName = thread.agentId === null ? DEFAULT_AGENT.name : agents.find(item => item.agent_id === thread.agentId)?.name ?? t('사용할 수 없는 에이전트');
          const selected = page === 'chat' && currentThreadId === thread.id;
          return <div key={thread.id} className={'history-row' + (selected ? ' selected' : '')}>
            <button type="button" disabled={chatBusy || deletingThread === thread.id}
              className={selected ? 'selected' : ''} aria-current={selected ? 'true' : undefined}
              aria-label={tf('대화 열기: {title}', { title })} title={`${title} · ${agentName}`}
              onClick={() => openSavedConversation(thread)}>
              <MessageSquare size={15} />
              <span><strong>{title}</strong><small>{agentName}</small></span>
            </button>
            {permissions['chat.history_delete'] && <button type="button" className="history-delete" disabled={chatBusy || !!deletingThread}
              aria-label={`${t('대화 지우기')}: ${title}`} title={t('대화 지우기')} onClick={() => deleteConversation(thread)}>
              {deletingThread === thread.id ? <LoaderCircle size={14} className="spin" /> : <Trash2 size={14} />}</button>}
          </div>;
        })}
      </section>}
      {session && <div className="sidebar-bottom user-card">
        <span className="avatar" aria-hidden="true">{(me?.attributes?.name ?? session.userId).charAt(0)}</span>
        <span className="user-meta"><strong>{me?.attributes?.name ?? session.userId}</strong>
          <small>{me ? [session.userId, profilePosition, me.attributes?.dept_id !== undefined && tf('부서 {id}', { id: me.attributes.dept_id })].filter(Boolean).join(' · ') : session.userId}</small></span>
        <button type="button" className="logout-button" disabled={chatBusy} onClick={session.logout} title={t('로그아웃')} aria-label={t('로그아웃')}><LogOut size={16} /></button>
      </div>}
      {!session && <div className="sidebar-bottom user-switch">
        <span className="avatar" aria-hidden="true"><UserRound size={16} /></span>
        <select aria-label={t('개발용 사용자')} disabled={chatBusy} value={user} onChange={event => setUser(event.target.value)}>
          {(users.length ? users : [{ user_id: user, roles: [] }]).map(u => <option key={u.user_id} value={u.user_id}>
            {u.user_id} · {u.attributes?.position?.trim() || t('직급 미등록')}{u.attributes?.dept_id !== undefined ? ` · ${tf('부서 {id}', { id: u.attributes.dept_id })}` : ''}
          </option>)}
        </select>
      </div>}
    </aside>}
    <main className={'workspace ' + (page === 'chat' ? 'chat-workspace' : '')}>
      <header className="topbar"><span className="breadcrumb">{route && <><route.icon size={16} />{t(route.name)}</>}</span>
        <span className="topbar-right">
          {me && <span className="whoami"><span className="status-dot" />{me.attributes?.name ?? me.user_id} · {profilePosition}</span>}
          <LangToggle />
          <button type="button" className="theme-toggle" onClick={() => setTheme(theme === 'dark' ? 'light' : 'dark')}
            aria-label={t(theme === 'dark' ? '라이트 모드로' : '다크 모드로')} title={t(theme === 'dark' ? '라이트 모드로' : '다크 모드로')}>
            {theme === 'dark' ? <Sun size={16} /> : <Moon size={16} />}</button>
        </span></header>
      {notice && page === 'chat' && <p role="status" className={'notice floating ' + notice.tone}>{notice.text}<button className="icon" onClick={() => setNotice(null)} aria-label={t('닫기')}><X size={14} /></button></p>}
      {!route ? <div className="page"><p role="status">{notice?.text ?? t(permissions ? '볼 수 있는 페이지가 없습니다.' : '계정 권한을 확인하는 중입니다.')}</p></div>
      : page === 'chat' && viewing ? <ReadOnlyConversation thread={viewing}
        agentName={viewingAgent?.name ?? t('사용할 수 없는 에이전트')}
        reason={t(viewingAgent ? '이 대화의 에이전트가 비활성화되었습니다.' : '이 대화의 에이전트가 삭제되었거나 사용 권한이 없습니다.')}
        onLeave={() => newConversation(activeId)} />
      : page === 'chat' ? <ChatPage key={`${user}:${chatView}`} user={user} tools={tools} agents={agents} activeId={activeId} setActiveId={setActiveId} onBusyChange={setChatBusy}
        chatHistory={chatHistory} changeConversation={changeConversation} newConversation={newConversation} notify={notify} permissions={permissions} />
      : <div className={'page' + (editingWorkflow ? ' developer-page' : '')}>
        {!editingWorkflow && <div className="page-heading"><div className="hero-icon small"><route.icon size={25} /></div><h1>{t(route.name)}</h1>
          <p>{t({
            create: createMode ? '필요한 역할을 설명하면 LLM이 이름, 프롬프트, 도구를 골라 초안을 만듭니다.' : '에이전트를 만들 방식을 선택하세요.',
            agents: '내가 만든 에이전트와 공유받은 에이전트를 관리하세요. 부서장은 부서원의 에이전트를 비활성화할 수 있습니다.',
            inbox: '에이전트가 보낸 알림입니다. 본인 알림만 보입니다.',
            documents: '에이전트가 내 작업에서 만든 보고서와 문서를 확인하고 PDF 또는 DOCX로 내려받을 수 있어요.',
            shares: '부서·전사 공유는 바로 위 관리자가 승인해야 적용됩니다.',
            templates: '관리자가 미리 만든 업무 에이전트로 시작하세요. 고른 뒤 내용을 고쳐 내 에이전트로 저장합니다.',
            tools: '관리자가 등록한 도구입니다. 에이전트를 만들 때 이 중에서 고릅니다.',
            'admin-tools': '도구별 활성 상태를 관리합니다.',
            knowledge: '에이전트가 검색해서 답할 수 있는 사내 문서입니다. 지금은 전사 공개 문서만 보여 줍니다.',
          }[page])}</p>
        </div>}
        {notice && <p role="status" className={'notice ' + notice.tone}>{notice.text}</p>}
        {page === 'admin-home' && <AdminHome key={user} loadSummary={loadDashboard} />}
        {developerMode && <WorkflowWorkspace key={user} user={user} draft={workflow} setDraft={setWorkflow} request={requestWorkflows}
          tools={tools} agents={agents.filter(agent => agent.can_copy && !agent.workflow_id)}
          theme={theme} paletteHost={workflowPaletteHost} onBack={() => { location.hash = returnPage; }}
          onSaved={async id => {
            await refreshAgents();
            if (permissions?.agents) setEditingId(id);
            location.hash = permissions?.agents ? 'agents' : returnPage;
            setTimeout(() => notify(t('에이전트 워크플로를 저장했습니다.'), 'ok'));
          }} />}
        {page === 'admin-logs' && <ActivityLogs key={user} request={loadActivity} loadMembers={adminMembers} loadDepartments={loadDepartments} />}
        {page === 'create' && !createMode && <section className="agent-create-options" aria-label={t('에이전트 만들기 방식')}>
          <button type="button" className="panel agent-create-option" onClick={() => { setDraft(null); setCreateMode('natural'); }}>
            <span className="agent-create-icon"><Sparkles size={26} aria-hidden="true" /></span>
            <span><strong>{t('자연어')}</strong><small>{t('설명으로 에이전트 초안 만들기')}</small></span>
          </button>
          {permissions?.templates && <a className="panel agent-create-option" href="#templates">
            <span className="agent-create-icon"><LayoutTemplate size={26} aria-hidden="true" /></span>
            <span><strong>{t('템플릿')}</strong><small>{t('시나리오 템플릿으로 시작하기')}</small></span>
          </a>}
          {permissions?.['create.save'] && <button type="button" className="panel agent-create-option" onClick={() => openWorkflow()}>
            <span className="agent-create-icon"><Workflow size={26} aria-hidden="true" /></span>
            <span><strong>D&D</strong><small>{t('노드를 배치하고 연결하기')}</small></span>
          </button>}
        </section>}
        {page === 'create' && createMode && <><div className="actions start"><button type="button" className="quiet"
          onClick={() => setCreateMode('')}>{t('만들기 방식 선택')}</button></div>
          <CreatePage user={user} tools={tools} docs={agentDocs} draft={draft} setDraft={setDraft} notify={notify} permissions={permissions}
          onCreated={agent => { setCreateMode(''); refreshAgents(); setEditingId(agent.agent_id); location.hash = 'agents'; setTimeout(() => notify(tf("'{name}' 에이전트를 만들었습니다.", { name: agent.name }), 'ok')); }} /></>}
        {page === 'agents' && <AgentsPage user={user} agents={agents} tools={tools} docs={agentDocs} editingId={editingId} setEditingId={setEditingId}
          refresh={refreshAgents} openChat={openChat} openWorkflow={openWorkflow} requestWorkflows={requestWorkflows}
          onCopied={openAgentCopy} notify={notify} permissions={permissions} />}
        {page === 'inbox' && <>
          {(permissions['inbox.sent'] || permissions['inbox.received']) &&
            <SharesPage user={user} notify={notify} refreshAgents={refreshAgents} permissions={permissions} surface="inbox" />}
          {permissions['inbox.alerts'] && <InboxPage user={user} notify={notify} onChange={setUnread} canDelete={permissions['inbox.delete']} />}
        </>}
        {page === 'admin-agents' && <AdminAgents key={user} request={adminAgents} changeStatus={adminAgentStatus} />}
        {page === 'admin-shares' && <SharesPage key={user} user={user} notify={notify} admin />}
        {page === 'admin-permissions' &&
          <AdminManagement key={user} pages={navigation} membersRequest={adminMembers}
            permissionsRequest={adminPermissions} loadDepartments={loadDepartments} />}
        {page === 'admin-members' && <MembersPage key={user} request={adminMembers} loadDepartments={loadDepartments} />}
        {page === 'admin-knowledge' && <AdminKnowledgePage key={user} request={adminKnowledge} />}
        {page === 'documents' && <DocumentsPage user={user} notify={notify} canDownload={permissions['documents.download']} canDelete={permissions['documents.delete']} />}
        {page === 'shares' && <SharesPage user={user} notify={notify} refreshAgents={refreshAgents} permissions={permissions} />}
        {page === 'admin-tools' && <AdminTools key={user} request={adminTools} effectLabel={translated(EFFECT)} Badge={Badge} notify={notify} />}
        {page === 'tools' && <ToolCatalog tools={tools} effectLabel={translated(EFFECT)} Badge={Badge} compact
          canSearch={permissions?.['tools.search']} canExpand={permissions?.['tools.detail']} />}
        {page === 'templates' && <TemplatesPage user={user} me={me} tools={tools} setDraft={setDraft} notify={notify}
          canUse={permissions['templates.use'] && permissions['create.save']}
          onUse={() => { setCreateMode('natural'); location.hash = 'create'; }} />}
        {page === 'knowledge' && <KnowledgePage key={user} load={loadKnowledge} notify={notify} />}
      </div>}
    </main>
  </div>;
}

// 서버의 로그인 방식을 먼저 묻는다: dev 면 지금처럼 사용자 선택, session 이면 로그인 화면 → 로그인한 사람으로 App
function Root() {
  const [auth, setAuth] = useState({ mode: null, userId: null, message: '' });
  const [theme, setTheme] = useState(readTheme);
  useLang();  // 언어를 바꾸면 여기서부터 화면 전체를 다시 그린다 (i18n.js)
  useEffect(() => {
    document.documentElement.dataset.theme = theme;
    try { localStorage.setItem(themeKey, theme); } catch { /* 저장 못 해도 동작 */ }
  }, [theme]);

  useEffect(() => {
    let cancelled = false;
    (async () => {
      try {
        const { mode } = await (await fetch('/api/auth/mode')).json();
        if (mode !== 'session') { if (!cancelled) setAuth({ mode: 'dev', userId: null, message: '' }); return; }
        const res = await fetch('/api/me');  // 쿠키가 살아 있으면 다시 로그인하지 않는다
        const me = res.ok ? await res.json() : null;
        if (!cancelled) setAuth({ mode, userId: me?.user_id ?? null, message: '' });
      } catch {
        if (!cancelled) setAuth({ mode: 'dev', userId: null, message: '' });  // 서버가 꺼져 있으면 기존 화면이 오류를 보여 준다
      }
    })();
    return () => { cancelled = true; };
  }, []);

  useEffect(() => {
    if (auth.mode !== 'session' || !auth.userId) return undefined;
    const expired = () => setAuth({ mode: 'session', userId: null, message: t('로그인이 만료되었습니다. 다시 로그인해 주세요.') });
    addEventListener('auth-expired', expired);
    return () => removeEventListener('auth-expired', expired);
  }, [auth.mode, auth.userId]);

  async function logout() {
    await fetch('/api/auth/logout', { method: 'POST' }).catch(() => null);
    setAuth({ mode: 'session', userId: null, message: t('로그아웃했습니다.'), tone: 'ok' });
  }

  if (!auth.mode) return null;
  if (auth.mode === 'session' && !auth.userId) {
    return <LoginScreen key={auth.message} message={auth.message} tone={auth.tone} theme={theme} setTheme={setTheme}
      onLogin={user => setAuth({ mode: 'session', userId: user.user_id, message: '' })} />;
  }
  return <App key={auth.userId ?? 'dev'} theme={theme} setTheme={setTheme} session={auth.mode === 'session' ? { userId: auth.userId, logout } : null} />;
}

createRoot(document.getElementById('root')).render(<Root />);
