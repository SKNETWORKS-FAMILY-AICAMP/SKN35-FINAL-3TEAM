// 도구 아이콘·색과, 도구가 많아져도 정리되는 분류별 목록 (편집용 ToolPicker, 목록 화면용 ToolCatalog).
// 아이콘: 도구 이름 → 이름·설명의 낱말 → 업무 분류 → 하는 일(조회/등록/발송) 순. 색: 업무 분류마다 하나.
import React, { useMemo, useState } from 'react';
import {
  Asterisk, BookOpenText, Calculator, CalendarDays, ChevronRight, ClipboardCheck, ClipboardList, Eye, FileSearch, FileText,
  FileUp, Globe, Mail, MailOpen, MailSearch, Minus, PenLine, Plus, Send, TrendingUp, Wrench, X, Landmark,
} from 'lucide-react';
import { EFFECT } from '../../lib/format';
import { Badge, EmptyState, SearchInput } from '../../ui';

const BY_NAME = {
  add: Plus, subtract: Minus, multiply: Asterisk, calculate: Calculator,
  search_doc: FileSearch, get_doc_chunk: BookOpenText, parse_doc: FileUp, fill_document: FileText,
  today: CalendarDays,
  get_review_case: ClipboardList, submit_review_request: ClipboardCheck,
  search_mail: MailSearch, read_mail: MailOpen, send_mail: Send,
  market_snapshot: TrendingUp, market_history: TrendingUp, loans_maturing: Landmark,
};
const BY_WORD = [
  [/mail|메일/i, Mail], [/doc|문서|규정|report|리포트/i, FileText], [/date|day|날짜|기한|만기/i, CalendarDays],
  [/review|심사/i, ClipboardList], [/calc|계산|sum|rate|금리|환율/i, Calculator], [/web|search|검색/i, Globe],
];
const BY_DOMAIN = { 계산: Calculator, 문서: FileText, 날짜: CalendarDays, 심사: ClipboardList, 메일: Mail, 시장: TrendingUp, 여신: Landmark };
const BY_EFFECT = { read: Eye, write: PenLine, send: Send };
const HUES = { 계산: '#e67f2b', 문서: '#3182f6', 날짜: '#0aa5a0', 심사: '#8e57e7', 메일: '#d64bb5', 시장: '#16a34a', 여신: '#c2410c', 기타: '#7b8494' };
const PALETTE = ['#5e56f0', '#20ab55', '#e1535d', '#a9b110', '#424fab', '#edae0d', '#068e95'];

export function toolHue(domain) {
  const key = domain || '기타';
  if (HUES[key]) return HUES[key];
  let h = 0;
  for (const ch of key) h = (h * 31 + ch.charCodeAt(0)) >>> 0;
  return PALETTE[h % PALETTE.length];
}

export function toolIcon({ name, display_name = '', description = '', domain, effect }) {
  if (BY_NAME[name]) return BY_NAME[name];
  const word = BY_WORD.find(([re]) => re.test(`${name} ${display_name} ${description}`));
  return word?.[1] ?? BY_DOMAIN[domain] ?? BY_EFFECT[effect] ?? Wrench;
}

export function ToolIcon({ tool, size = 16, box = 32 }) {
  const Icon = toolIcon(tool);
  return <span className="tool-icon" style={{ '--hue': toolHue(tool.domain), width: box, height: box }} aria-hidden="true"><Icon size={size} /></span>;
}

// 도구 설명은 LLM 에게 주는 지침이라 길다. 화면에는 첫 문장만
export function splitDesc(text = '') {
  const t = (text ?? '').trim();
  const m = t.match(/^(.+?[.。!?])(\s+|$)/);
  const first = m ? m[1] : t;
  return { short: first.length > 90 ? first.slice(0, 88) + '…' : first, more: t.length > first.length || first.length > 90 };
}

const effectTone = { read: '', write: 'warn', send: 'violet' };
export const EffectBadge = ({ effect }) => <Badge tone={effectTone[effect] ?? ''}>{EFFECT[effect] ?? effect}</Badge>;

const norm = text => (text ?? '').toLowerCase();
function matches(tool, q) {
  if (!q) return true;
  const hay = norm(`${tool.name} ${tool.display_name} ${tool.description} ${tool.domain}`);
  return q.split(/\s+/).filter(Boolean).every(word => hay.includes(word));
}
function group(tools) {
  const groups = new Map();
  for (const tool of tools) {
    const key = tool.domain || '기타';
    groups.set(key, [...(groups.get(key) ?? []), tool]);
  }
  return [...groups];
}

// 에이전트 편집용: 검색 + 고른 도구 칩 + 분류별 접기
export function ToolPicker({ tools, selected, suggested = [], onChange }) {
  const [query, setQuery] = useState('');
  const q = norm(query.trim());
  const visible = useMemo(() => tools.filter(tool => matches(tool, q)), [tools, q]);
  const groups = group(visible);
  const [open, setOpen] = useState(() => new Set(group(tools)
    .filter(([, items]) => items.some(t => selected.includes(t.name) || suggested.includes(t.name))).map(([d]) => d)));
  const toggleGroup = domain => setOpen(previous => { const next = new Set(previous); next.has(domain) ? next.delete(domain) : next.add(domain); return next; });
  const allOpen = groups.length > 0 && groups.every(([d]) => open.has(d));
  const toggle = (name, on) => onChange(on ? [...selected, name] : selected.filter(item => item !== name));
  const chosen = tools.filter(tool => selected.includes(tool.name));

  return <div className="picker">
    <div className="picker-bar">
      <SearchInput value={query} onChange={setQuery} label="도구 검색" placeholder={`도구 ${tools.length}개 중 검색 (이름·설명·분류)`} />
      {!q && groups.length > 1 && <button type="button" className="btn btn-sm btn-ghost" onClick={() => setOpen(allOpen ? new Set() : new Set(groups.map(([d]) => d)))}>
        {allOpen ? '모두 접기' : '모두 펼치기'}</button>}
    </div>
    <div className="chosen" aria-live="polite">
      <span className="chosen-count">선택 {chosen.length}개</span>
      {chosen.map(tool => <span className="chosen-chip" key={tool.name} style={{ '--hue': toolHue(tool.domain) }}>
        {React.createElement(toolIcon(tool), { size: 13, 'aria-hidden': true })}{tool.display_name}
        <button type="button" aria-label={tool.display_name + ' 빼기'} onClick={() => toggle(tool.name, false)}><X size={12} /></button>
      </span>)}
    </div>
    <div className="picker-groups">
      {groups.map(([domain, items]) => {
        const isOpen = Boolean(q) || open.has(domain);
        const picked = items.filter(t => selected.includes(t.name)).length;
        return <section key={domain} className={'picker-group' + (isOpen ? ' open' : '')} style={{ '--hue': toolHue(domain) }}>
          <button type="button" className="picker-group-head" aria-expanded={isOpen} onClick={() => !q && toggleGroup(domain)}>
            <ChevronRight size={15} className="chev" aria-hidden="true" /><span className="group-dot" />
            <strong>{domain}</strong><span className="muted">{items.length}</span>
            {picked > 0 && <Badge tone="primary">{picked}개 선택</Badge>}
            {items.some(t => suggested.includes(t.name) && !selected.includes(t.name)) && <Badge tone="warn">추천 있음</Badge>}
          </button>
          {isOpen && <div className="picker-rows">
            {items.map(tool => {
              const on = selected.includes(tool.name);
              const hint = suggested.includes(tool.name) && !on;
              return <label key={tool.name} className={'picker-row' + (on ? ' checked' : '') + (hint ? ' suggested' : '')} title={tool.description}>
                <input type="checkbox" checked={on} onChange={event => toggle(tool.name, event.target.checked)} />
                <ToolIcon tool={tool} size={15} box={30} />
                <span className="picker-row-text"><span className="picker-row-title">{tool.display_name}<code>{tool.name}</code></span>
                  <small>{splitDesc(tool.description).short}</small></span>
                <span className="picker-row-badges"><EffectBadge effect={tool.effect} />{hint && <Badge tone="warn">추천</Badge>}</span>
              </label>;
            })}
          </div>}
        </section>;
      })}
    </div>
    {q && !visible.length && <p className="muted">"{query}"에 맞는 도구가 없습니다.</p>}
    {!tools.length && <p className="muted">등록된 도구가 없습니다.</p>}
  </div>;
}

function Desc({ text, canExpand }) {
  const [open, setOpen] = useState(false);
  const { short, more } = splitDesc(text);
  return <>
    <p className={'tool-card-desc' + (canExpand && open ? ' open' : '')}>{canExpand && open ? text : short}</p>
    {canExpand && more && <button type="button" className="link-button" onClick={() => setOpen(value => !value)}>{open ? '접기' : '자세히'}</button>}
  </>;
}

// 도구 목록 화면: 검색·필터 + 분류별 카드. renderControls 가 있으면 관리자용(상태 필터·스위치)
export function ToolCatalog({ tools, canSearch = true, canExpand = true, renderControls }) {
  const [query, setQuery] = useState('');
  const [domainFilter, setDomainFilter] = useState('');
  const [effectFilter, setEffectFilter] = useState('');
  const [statusFilter, setStatusFilter] = useState('');
  const [closed, setClosed] = useState(() => new Set());
  const q = canSearch ? norm(query.trim()) : '';
  const filtering = canSearch && Boolean(q || domainFilter || effectFilter || (renderControls && statusFilter));
  const domains = [...new Set(tools.map(tool => tool.domain || '기타'))].sort((a, b) => a.localeCompare(b, 'ko'));
  const visible = filtering ? tools.filter(tool => matches(tool, q) &&
    (!domainFilter || (tool.domain || '기타') === domainFilter) &&
    (!effectFilter || tool.effect === effectFilter) &&
    (!renderControls || !statusFilter || tool.enabled === (statusFilter === 'enabled'))) : tools;
  const groups = group(visible);

  return <div className="catalog">
    {canSearch && <div className="toolbar">
      <SearchInput value={query} onChange={setQuery} label="도구 검색" placeholder={`도구 ${tools.length}개 중 검색`} />
      <select className="select" aria-label="업무 분류" value={domainFilter} onChange={event => setDomainFilter(event.target.value)}>
        <option value="">전체 분류</option>{domains.map(domain => <option key={domain}>{domain}</option>)}
      </select>
      <select className="select" aria-label="동작" value={effectFilter} onChange={event => setEffectFilter(event.target.value)}>
        <option value="">전체 동작</option>{Object.entries(EFFECT).map(([id, label]) => <option key={id} value={id}>{label}</option>)}
      </select>
      {renderControls && <select className="select" aria-label="상태" value={statusFilter} onChange={event => setStatusFilter(event.target.value)}>
        <option value="">전체 상태</option><option value="enabled">활성</option><option value="disabled">비활성</option>
      </select>}
      <span className="spacer" />
      {filtering ? <>
        <span className="toolbar-count" role="status"><strong>{visible.length}</strong>개 표시</span>
        <button type="button" className="btn btn-sm btn-ghost" onClick={() => { setQuery(''); setDomainFilter(''); setEffectFilter(''); setStatusFilter(''); }}>초기화</button>
      </> : <span className="toolbar-count">전체 <strong>{tools.length}</strong>개</span>}
    </div>}
    {groups.map(([domain, items]) => {
      const isOpen = filtering || !closed.has(domain);
      return <section key={domain} className="catalog-group" style={{ '--hue': toolHue(domain) }}>
        <button type="button" className="catalog-group-head" aria-expanded={isOpen} onClick={() => !filtering && setClosed(previous => {
          const next = new Set(previous); next.has(domain) ? next.delete(domain) : next.add(domain); return next;
        })}><ChevronRight size={15} className="chev" aria-hidden="true" /><span className="group-dot" /><strong>{domain}</strong><span className="muted">{items.length}개</span></button>
        {isOpen && <ul className="catalog-grid">{items.map(tool => <li key={tool.name} className={'tool-card' + (renderControls && !tool.enabled ? ' disabled' : '')}>
          <div className="tool-card-head">
            <ToolIcon tool={tool} size={17} box={36} />
            <div className="tool-card-name"><h3 title={tool.display_name}>{tool.display_name}</h3><code title={tool.name}>{tool.name}</code></div>
            {renderControls ? renderControls(tool) : <EffectBadge effect={tool.effect} />}
          </div>
          <Desc text={tool.description} canExpand={canExpand} />
          {renderControls && <div className="tool-card-foot"><EffectBadge effect={tool.effect} />
            <Badge tone={tool.enabled ? 'ok' : 'off'}>{tool.enabled ? '활성' : '비활성'}</Badge></div>}
        </li>)}</ul>}
      </section>;
    })}
    {tools.length > 0 && !groups.length && <EmptyState compact title="조건에 맞는 도구가 없습니다" description="검색어나 필터를 바꿔 보세요." />}
    {!tools.length && <EmptyState title="등록된 도구가 없습니다" />}
  </div>;
}
