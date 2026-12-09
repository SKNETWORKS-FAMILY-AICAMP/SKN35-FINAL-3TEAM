// 에이전트 만들기: 방식 고르기(자연어 / 템플릿 / D&D) → 자연어면 설명으로 초안을 만들고 다듬어 저장한다.
import React, { useState } from 'react';
import { ArrowLeft, ArrowRight, CircleAlert, LayoutTemplate, PenLine, Sparkles, Users, Workflow } from 'lucide-react';
import { api } from '../../lib/api';
import { Field, Notice, PageHeader, Spinner } from '../../ui';
import { AgentEditor } from './AgentEditor';

const blank = { name: '', description: '', system_prompt: '', tools: [] };

export function CreateOptions({ permissions, onNatural, onWorkflow }) {
  const options = [
    { key: 'natural', icon: Sparkles, title: '설명으로 만들기', badge: '추천',
      text: '필요한 일을 문장으로 설명하면 LLM이 이름·프롬프트·도구를 골라 초안을 만듭니다.', onClick: onNatural, show: true },
    { key: 'template', icon: LayoutTemplate, title: '템플릿으로 시작',
      text: '관리자가 미리 구성한 업무 시나리오를 골라 내 에이전트로 고칩니다.', href: '#templates', show: permissions.templates },
    { key: 'dnd', icon: Workflow, title: '노드로 직접 구성 (D&D)',
      text: 'LLM·도구·조건·사람 승인 노드를 캔버스에 놓고 연결해 워크플로를 만듭니다.', onClick: onWorkflow, show: permissions['create.save'] },
  ].filter(item => item.show);
  return <div className="option-grid">{options.map(({ key, icon: Icon, title, text, badge, href, onClick }) => {
    const body = <>
      <span className="option-icon"><Icon size={22} aria-hidden="true" /></span>
      <span className="option-title">{title}{badge && <span className="badge primary">{badge}</span>}</span>
      <span className="option-text">{text}</span>
      <span className="option-go">시작하기<ArrowRight size={15} aria-hidden="true" /></span>
    </>;
    return href ? <a key={key} className="option-card" href={href}>{body}</a>
      : <button key={key} type="button" className="option-card" onClick={onClick}>{body}</button>;
  })}</div>;
}

export function CreatePage({ user, tools, docs, draft, setDraft, onCreated, notify, permissions, onBack, onTeam, onFlow }) {
  const [brief, setBrief] = useState('');
  const [drafting, setDrafting] = useState(false);
  const [saving, setSaving] = useState(false);
  const [info, setInfo] = useState('');
  const [missing, setMissing] = useState([]);

  async function makeDraft(event) {
    event.preventDefault();
    if (!brief.trim() || drafting) return;
    setDrafting(true); setInfo(''); setMissing([]);
    try {
      const d = await api(user, '/api/agents/draft', { method: 'POST', body: { description: brief.trim() } });
      setDraft({ value: { name: d.name, description: d.description, system_prompt: d.system_prompt, tools: d.tools }, suggested: d.suggested_tools || [], team: Boolean(d.team_suggested), version: Date.now() });
      const notes = [];
      if (d.source === 'fallback') notes.push('LLM 답을 쓸 수 없어 기본 초안을 만들었습니다. 내용을 직접 다듬어 주세요.');
      if (d.dropped_tools?.length) notes.push('등록되지 않은 도구는 뺐습니다: ' + d.dropped_tools.join(', '));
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
      setDraft(null); setBrief(''); setInfo(''); setMissing([]);
      onCreated(agent);
    } catch (error) {
      notify(error.message);
    } finally {
      setSaving(false);
    }
  }

  return <div className="page narrow">
    <button type="button" className="btn btn-ghost btn-sm back-link" onClick={onBack}><ArrowLeft size={15} />만들기 방식 선택</button>
    <PageHeader title="설명으로 에이전트 만들기" description="필요한 역할을 설명하면 LLM이 이름, 프롬프트, 도구를 골라 초안을 만듭니다. 초안은 저장 전에 얼마든지 고칠 수 있습니다." />
    {(permissions['create.draft'] || permissions['create.save']) && <form className="card" onSubmit={permissions['create.draft'] ? makeDraft : event => event.preventDefault()}>
      <div className="card-header"><div><h2><span className="step-no">1</span>어떤 에이전트가 필요한가요?</h2></div></div>
      <div className="card-body">
        {permissions['create.draft'] && <Field label="에이전트 설명" hint={`${brief.length} / 1,200자`}>
          <textarea rows={4} value={brief} maxLength={1200} onChange={event => setBrief(event.target.value)}
            placeholder="예: 회의 메모를 요약하고 후속 작업을 체크리스트로 정리하는 에이전트를 만들어 줘." /></Field>}
      </div>
      <div className="card-footer">
        {permissions['create.save'] && <button type="button" className="btn" onClick={() => { setDraft({ value: blank, version: Date.now() }); setInfo(''); setMissing([]); }}>
          <PenLine size={15} />직접 입력</button>}
        {permissions['create.draft'] && <button className="btn btn-primary" disabled={!brief.trim() || drafting}>
          {drafting ? <Spinner size={15} /> : <Sparkles size={15} />}{drafting ? 'LLM이 초안을 만드는 중… (20~40초)' : '초안 생성'}</button>}
      </div>
    </form>}
    {info && <Notice tone="info">{info}</Notice>}
    {missing.length > 0 && <Notice tone="warn" icon={CircleAlert}>
      <strong>등록된 도구로는 아직 할 수 없는 일</strong>
      <ul className="plain-list">{missing.map(item => <li key={item}>{item}</li>)}</ul>
      <p>이 일은 에이전트가 할 수 없다고 안내합니다. 필요하면 관리자에게 도구 등록을 요청하세요.</p>
    </Notice>}
    {draft?.team && permissions['create.save'] && onTeam && <Notice tone="info" icon={Users}>
      <strong>발송 도구가 있어 팀 에이전트를 권합니다</strong>
      <p>한 에이전트가 찾고 쓰고 보내는 대신 조회 → 작성 → 검증 → 실행 역할로 나눕니다. 실행 역할은 검증을 거친 내용만 보내고, 고객 발송은 상급자 승인을 받습니다.</p>
      <button type="button" className="btn btn-sm" onClick={() => onTeam({ ...draft.value, tools: [...new Set([...(draft.value.tools || []), ...(draft.suggested || [])])] })}>
        <Users size={15} />팀 에이전트로 만들기</button>
    </Notice>}
    {draft && permissions['create.save'] && <section className="card">
      <div className="card-header"><div><h2><span className="step-no">2</span>에이전트 설정</h2>
        <p>저장하면 개인용으로 만들어집니다. 부서·전사 공유는 저장 후 상사 승인을 받아야 합니다.</p></div></div>
      <div className="card-body">
        <AgentEditor key={draft.version} framed={false} draft={draft.value} suggested={draft.suggested || []} tools={tools} docs={docs}
          onSave={save} submitLabel="에이전트 저장" busy={saving} onFlow={onFlow} />
      </div>
    </section>}
  </div>;
}
