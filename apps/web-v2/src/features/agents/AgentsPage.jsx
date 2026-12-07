// 에이전트 목록: 만든 사람 기준 탭 + 카드. 카드를 누르면 오른쪽 상세 창에서 작업·공유·수정한다.
import React, { useState } from 'react';
import { Bot, Copy, Lock, MessageSquare, Plus, Power, PowerOff, Share2, Sparkles, Trash2, Undo2, Workflow } from 'lucide-react';
import { api } from '../../lib/api';
import { AGENT_STATUS, SCOPE, lockReason } from '../../lib/format';
import { Badge, Drawer, EmptyState, Field, Notice, PageHeader, SearchInput, Spinner, Tabs } from '../../ui';
import { useConfirm } from '../../ui/feedback';
import { AgentEditor } from './AgentEditor';
import { HiddenDocsNotice, pinnedIds } from './DocPicker';
import { AgentWorkflowMembers } from './AgentWorkflowMembers';

// 범위로 나누면 내가 부서 공유한 에이전트가 '부서 공유' 탭에 없어 헷갈린다 → 만든 사람 기준 (범위는 배지로)
const TABS = [
  { key: 'all', label: '전체', noun: '에이전트', test: () => true },
  { key: 'mine', label: '내가 만든 것', noun: '내가 만든 에이전트', test: (agent, user) => agent.owner_user_id === user },
  { key: 'shared', label: '공유받은 것', noun: '공유받은 에이전트', test: (agent, user) => agent.owner_user_id !== user },
];
const scopeTone = { personal: '', dept: 'primary', company: 'violet' };

function AgentBadges({ agent, user }) {
  return <span className="badge-row">
    <Badge tone={scopeTone[agent.scope]}>{SCOPE[agent.scope]}</Badge>
    {agent.status !== 'active' && <Badge tone="off">{AGENT_STATUS[agent.status]}</Badge>}
    {agent.pending_share_scope && <Badge tone="warn">{SCOPE[agent.pending_share_scope]} 승인 대기</Badge>}
    {(agent.docs?.length > 0 || agent.hidden_doc_count > 0) && <Badge>문서 {(agent.docs?.length ?? 0) + (agent.hidden_doc_count ?? 0)} · {agent.required_grade}등급</Badge>}
    {agent.owner_user_id !== user && <Badge tone="outline">{agent.owner_user_id}</Badge>}
  </span>;
}

function ShareForm({ agent, onRequest }) {
  const [scope, setScope] = useState(agent.scope === 'dept' ? 'company' : 'dept');
  const [comment, setComment] = useState('');
  const [busy, setBusy] = useState(false);
  return <form className="card card-pad share-form" onSubmit={async event => {
    event.preventDefault();
    setBusy(true);
    await onRequest(scope, comment.trim());
    setBusy(false);
  }}>
    <h3 className="section-title"><Share2 size={16} aria-hidden="true" />공유 요청</h3>
    <p className="muted">바로 위 관리자가 승인하면 공유됩니다. 공유 중에는 수정할 수 없습니다.</p>
    <div className="share-form-row">
      <Field label="공유 범위"><select value={scope} onChange={event => setScope(event.target.value)}>
        {agent.scope === 'personal' && <option value="dept">부서 공유</option>}
        <option value="company">전사 공유</option>
      </select></Field>
      <Field label="요청 사유 (선택)"><input value={comment} maxLength={1000} onChange={event => setComment(event.target.value)} placeholder="예: 팀 전체가 같은 양식으로 쓰도록" /></Field>
      <button className="btn btn-primary" disabled={busy}>{busy ? <Spinner size={15} /> : <Share2 size={15} />}요청 보내기</button>
    </div>
  </form>;
}

function AgentDetail({ agent, user, tools, docs, permissions, refresh, notify, openChat, openWorkflow, requestWorkflows, onCopied, onClose }) {
  const confirm = useConfirm();
  const [saving, setSaving] = useState(false);
  const [working, setWorking] = useState(false);
  const [copyName, setCopyName] = useState(null);
  const canShare = permissions['agents.share'] && agent.can_request_share;
  const canCopy = agent.can_copy && permissions['create.save'];

  async function run(path, options, message) {
    setWorking(true);
    try {
      await api(user, path, options);
      notify(message, 'ok');
    } catch (error) {
      notify(error.message);
    }
    await refresh();
    setWorking(false);
  }

  async function save(value) {
    setSaving(true);
    const body = { ...value };
    // 고정 문서를 건드리지 않았으면 보내지 않는다 (내가 못 보게 된 고정 문서가 저장하면서 빠지지 않게)
    if ((value.doc_ids ?? []).join() === pinnedIds(agent).join()) delete body.doc_ids;
    await run('/api/agents/' + agent.agent_id, { method: 'PATCH', body }, '변경사항을 저장했습니다. 변경된 설정은 새 대화에서 테스트해 주세요.');
    setSaving(false);
  }

  async function copy(event) {
    event.preventDefault();
    const name = copyName?.trim();
    if (!canCopy || !name || working) return;
    setWorking(true);
    try {
      const duplicate = await api(user, `/api/agents/${encodeURIComponent(agent.agent_id)}/copy`, { method: 'POST', body: { name } });
      setCopyName(null);
      onCopied(duplicate);
    } catch (error) {
      notify(error.message);
    } finally {
      setWorking(false);
    }
  }

  async function remove() {
    if (await confirm({ title: '에이전트 삭제', body: `'${agent.name}' 에이전트를 삭제할까요?\n되돌릴 수 없습니다.`, confirmLabel: '삭제', danger: true })) {
      await run('/api/agents/' + agent.agent_id, { method: 'DELETE' }, '삭제했습니다.');
      onClose();
    }
  }

  const Icon = agent.is_workflow ? Workflow : Bot;
  return <Drawer width={780} onClose={onClose} busy={saving} label={agent.name + ' 상세'}
    title={<span className="drawer-agent-title"><span className="avatar agent"><Icon size={17} aria-hidden="true" /></span>{agent.name}</span>}
    subtitle={agent.description || '설명 없음'}>
    <div className="detail-meta"><AgentBadges agent={agent} user={user} />
      {agent.owner_user_id !== user && <span className="muted">만든 사람 {agent.owner_name ?? agent.owner_user_id}</span>}</div>
    <div className="detail-actions">
      {permissions['agents.run'] && permissions.chat && agent.status === 'active' &&
        <button type="button" className="btn btn-primary btn-sm" onClick={() => openChat(agent.agent_id)}><MessageSquare size={15} />이 에이전트로 작업</button>}
      <button type="button" className="btn btn-sm" onClick={() => openWorkflow(agent)}><Workflow size={15} />Workflow</button>
      {canCopy && <button type="button" className="btn btn-sm" disabled={working} onClick={() => {
        const suffix = ' (복사본)';
        setCopyName(agent.name.slice(0, 100 - suffix.length).trimEnd() + suffix);
      }}><Copy size={15} />내 에이전트로 복사</button>}
      {permissions['agents.unshare'] && agent.can_unshare && <button type="button" className="btn btn-sm" disabled={working}
        onClick={() => run(`/api/agents/${agent.agent_id}/unshare`, { method: 'POST' }, '공유를 해제했습니다. 이제 수정할 수 있습니다.')}><Undo2 size={15} />공유 해제</button>}
      {permissions['agents.disable'] && agent.can_disable && <button type="button" className="btn btn-sm" disabled={working}
        onClick={() => run(`/api/agents/${agent.agent_id}/disable`, { method: 'POST' }, '비활성화했습니다.')}><PowerOff size={15} />비활성화</button>}
      {permissions['agents.enable'] && agent.can_enable && <button type="button" className="btn btn-sm" disabled={working}
        onClick={() => run(`/api/agents/${agent.agent_id}/enable`, { method: 'POST' }, '다시 활성화했습니다.')}><Power size={15} />활성화</button>}
      {permissions['agents.delete'] && agent.can_delete && <button type="button" className="btn btn-sm btn-danger-ghost" disabled={working} onClick={remove}><Trash2 size={15} />삭제</button>}
    </div>
    {canCopy && copyName !== null && <form className="card card-pad inline-form" onSubmit={copy}>
      <Field label="새 개인 에이전트 이름"><input required maxLength={100} value={copyName} disabled={working} autoFocus onChange={event => setCopyName(event.target.value)} /></Field>
      <div className="btn-row">
        <button type="button" className="btn" disabled={working} onClick={() => setCopyName(null)}>취소</button>
        <button type="submit" className="btn btn-primary" disabled={working || !copyName.trim()}>{working ? '복사 중…' : '복사해서 만들기'}</button>
      </div>
    </form>}
    {canShare && <ShareForm key={agent.agent_id + agent.scope} agent={agent} onRequest={(scope, comment) =>
      run(`/api/agents/${agent.agent_id}/share-requests`, { method: 'POST', body: { scope, comment } }, '공유 요청을 보냈습니다. 바로 위 관리자가 승인하면 공유됩니다.')} />}
    {agent.workflow_id
      ? <AgentWorkflowMembers key={agent.agent_id} agent={agent} tools={tools} request={requestWorkflows}
        canEdit={agent.owner_user_id === user && agent.can_edit && permissions['agents.edit']} refresh={refresh} />
      : <>
        {!agent.can_edit && <Notice tone="lock" icon={Lock}>{lockReason(agent, user)}</Notice>}
        <HiddenDocsNotice count={agent.hidden_doc_count} />
        <AgentEditor key={agent.agent_id + JSON.stringify(agent)} framed={false} draft={agent} tools={tools} docs={docs} onSave={save}
          submitLabel="변경사항 저장" disabled={!agent.can_edit || !permissions['agents.edit']} busy={saving} />
      </>}
  </Drawer>;
}

export function AgentsPage({ user, agents, loaded, tools, docs, editingId, setEditingId, refresh, openChat, openWorkflow, requestWorkflows, onCopied, notify, permissions, description }) {
  const [query, setQuery] = useState('');
  const [tab, setTab] = useState('all');
  const q = query.trim().toLowerCase();
  const matches = agents.filter(({ name, description: text }) => (name + ' ' + (text ?? '')).toLowerCase().includes(q));
  const current = TABS.find(item => item.key === tab) ?? TABS[0];
  const filtered = matches.filter(agent => current.test(agent, user));
  const editing = agents.find(agent => agent.agent_id === editingId);

  return <div className="page wide">
    <PageHeader title="에이전트 목록" description={description}
      actions={permissions.create && <a className="btn btn-primary" href="#create"><Plus size={16} />에이전트 만들기</a>} />
    <div className="list-head">
      <Tabs label="에이전트 묶음" value={tab} onChange={setTab}
        items={TABS.map(item => ({ key: item.key, label: item.label, count: matches.filter(agent => item.test(agent, user)).length }))} />
      <SearchInput value={query} onChange={setQuery} label="에이전트 검색" placeholder="이름·설명으로 검색" />
    </div>
    {filtered.length ? <div className="card-grid">{filtered.map(agent => {
      const Icon = agent.is_workflow ? Workflow : Bot;
      return <button type="button" key={agent.agent_id} className={'agent-card' + (agent.agent_id === editingId ? ' selected' : '') + (agent.status !== 'active' ? ' inactive' : '')}
        onClick={() => setEditingId(agent.agent_id)}>
        <span className="agent-card-head"><span className="avatar agent"><Icon size={17} aria-label={agent.is_workflow ? '워크플로' : undefined} /></span>
          <strong>{agent.name}</strong></span>
        <span className="agent-card-desc">{agent.description || '설명 없음'}</span>
        <AgentBadges agent={agent} user={user} />
      </button>;
    })}</div> : loaded ? <div className="card"><EmptyState icon={Sparkles}
      title={!agents.length ? '볼 수 있는 에이전트가 없습니다' : `${q ? `"${query.trim()}"에 맞는 ` : ''}${current.noun}가 없습니다`}
      description={!agents.length ? '에이전트 만들기에서 업무에 맞는 에이전트를 만들어 보세요.' : undefined}
      action={!agents.length && permissions.create && <a className="btn btn-primary" href="#create"><Plus size={15} />에이전트 만들기</a>} /></div>
      : <div className="card card-pad"><Spinner /> <span className="muted">에이전트를 불러오는 중입니다.</span></div>}
    {editing && <AgentDetail key={editing.agent_id} agent={editing} user={user} tools={tools} docs={docs} permissions={permissions}
      refresh={refresh} notify={notify} openChat={openChat} openWorkflow={openWorkflow} requestWorkflows={requestWorkflows}
      onCopied={onCopied} onClose={() => setEditingId(null)} />}
  </div>;
}
