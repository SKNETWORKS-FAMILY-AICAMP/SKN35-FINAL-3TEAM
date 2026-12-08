// 시나리오 템플릿. 사용자: 골라서 내 에이전트로 시작 / 관리자(템플릿 관리): 만들기·고치기·지우기.
// 도구가 아직 없거나 꺼진 템플릿은 '준비 중'.
import React, { useCallback, useEffect, useLayoutEffect, useRef, useState } from 'react';
import { LayoutTemplate, Pencil, Plus, Trash2 } from 'lucide-react';
import { api } from '../../lib/api';
import { Badge, Drawer, EmptyState, Loading, PageHeader } from '../../ui';
import { useConfirm } from '../../ui/feedback';
import { AgentEditor } from './AgentEditor';
import { toolHue } from '../tools/tool-visual';

const emptyTemplate = { name: '', description: '', system_prompt: '', tools: [], example: '' };

export function TemplatesPage({ user, tools, setDraft, notify, canUse, onUse, admin = false, title, description }) {
  const confirm = useConfirm();
  const [items, setItems] = useState(null);
  const [editing, setEditing] = useState(null);  // null | 'new' | 템플릿
  const [busy, setBusy] = useState(false);
  const tool = name => tools.find(item => item.name === name);

  const refresh = useCallback(async () => {
    try { setItems(await api(user, '/api/templates')); } catch (error) { notify(error.message); setItems([]); }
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
      setEditing(null); await refresh(); notify(`'${body.name}' 템플릿을 저장했습니다.`, 'ok');
    } catch (error) { notify(error.message); } finally { setBusy(false); }
  }

  async function remove(template) {
    if (!await confirm({ title: '템플릿 삭제', body: `'${template.name}' 템플릿을 지울까요?\n이미 이 템플릿으로 만든 에이전트는 그대로 남습니다.`, confirmLabel: '삭제', danger: true })) return;
    try { await api(user, '/api/templates/' + template.template_id, { method: 'DELETE' }); await refresh(); notify('템플릿을 지웠습니다.', 'ok'); }
    catch (error) { notify(error.message); }
  }

  return <div className="page wide">
    <PageHeader title={title} description={description}
      actions={admin && <button type="button" className="btn btn-primary" onClick={() => setEditing('new')}><Plus size={16} />새 템플릿</button>} />
    {items === null ? <Loading /> : items.length ? <div className="card-grid">{items.map(template => <TemplateCard key={template.template_id}
      template={template} tool={tool} admin={admin} canUse={canUse} onUse={use} onEdit={setEditing} onRemove={remove} />)}</div> : <div className="card"><EmptyState icon={LayoutTemplate} title="등록된 템플릿이 없습니다"
      action={admin && <button type="button" className="btn btn-primary" onClick={() => setEditing('new')}><Plus size={15} />새 템플릿</button>} /></div>}
    {editing && <Drawer width={780} title={editing === 'new' ? '새 템플릿' : '템플릿 수정'} busy={busy} onClose={() => setEditing(null)}
      subtitle="화면에서 만든 템플릿은 등록된 도구만 넣을 수 있습니다. 서버를 다시 켜면 기본 템플릿(config/agent_templates.yaml)으로 돌아갑니다.">
      <AgentEditor key={editing === 'new' ? 'new' : editing.template_id} framed={false} draft={editing === 'new' ? emptyTemplate : editing}
        tools={tools} onSave={save} submitLabel="템플릿 저장" busy={busy} withExample onCancel={() => setEditing(null)} />
    </Drawer>}
  </div>;
}

// 카드 한 장. 설명은 두 줄, 예시는 한 줄로 고정해 같은 줄의 카드끼리 선과 버튼 위치가 맞는다.
// 잘린 글이 있으면 바닥 줄 왼쪽에 '자세히'를 띄워 펼쳐 볼 수 있다.
function TemplateCard({ template, tool, admin, canUse, onUse, onEdit, onRemove }) {
  const [open, setOpen] = useState(false);
  const [clamped, setClamped] = useState(false);
  const descRef = useRef(null);
  const exampleRef = useRef(null);
  useLayoutEffect(() => {
    if (open) return undefined;
    const measure = () => setClamped([descRef.current, exampleRef.current].some(node => node && (
      node.scrollHeight > node.clientHeight + 1 || node.scrollWidth > node.clientWidth + 1)));
    measure();
    const observer = new ResizeObserver(measure);
    if (descRef.current) observer.observe(descRef.current);
    return () => observer.disconnect();
  }, [open, template.description, template.example]);

  return <article className={'template-card' + (template.available ? '' : ' unavailable') + (open ? ' open' : '')}>
    <div className="template-head">
      <span className="option-icon sm"><LayoutTemplate size={18} aria-hidden="true" /></span>
      {!template.available && <Badge tone="warn">{template.restricted_tool_count ? '비활성 도구 포함' : '준비 중'}</Badge>}
    </div>
    <h3 title={template.name}>{template.name}</h3>
    <p ref={descRef} className="template-desc">{template.description}</p>
    {template.example && <p ref={exampleRef} className="template-example">“{template.example}”</p>}
    <div className="tag-row">{template.tools.map(name => {
      const missing = template.missing_tools.includes(name);
      return <span key={name} className={'tool-tag' + (missing ? ' missing' : '')} style={{ '--hue': toolHue(tool(name)?.domain) }}>
        {missing ? name + ' (없음)' : tool(name)?.display_name ?? name}</span>;
    })}</div>
    <div className="template-foot">
      {(clamped || open) && <button type="button" className="link-button" aria-expanded={open} onClick={() => setOpen(value => !value)}>
        {open ? '접기' : '자세히'}</button>}
      <span className="template-foot-actions">
        {admin ? <>
          <button type="button" className="btn btn-sm" onClick={() => onEdit(template)}><Pencil size={14} />수정</button>
          <button type="button" className="btn btn-sm btn-danger-ghost" onClick={() => onRemove(template)}><Trash2 size={14} />삭제</button>
        </> : canUse && <button type="button" className="btn btn-sm btn-primary" disabled={!template.available} onClick={() => onUse(template)}>
          <Plus size={14} />{template.available ? '이 템플릿으로 시작' : template.restricted_tool_count ? '비활성 도구 포함' : '도구 준비 중'}</button>}
      </span>
    </div>
  </article>;
}
