// 에이전트 설정 폼: 이름·설명·시스템 프롬프트·도구·고정 문서 (템플릿 편집, 워크플로 구성 에이전트도 같이 쓴다)
import React, { useState } from 'react';
import { Check, CircleAlert, Workflow } from 'lucide-react';
import { Field, Spinner } from '../../ui';
import { ToolPicker } from '../tools/tool-visual';
import { DocPicker, pinnedIds } from './DocPicker';

export function AgentEditor({ draft, tools, docs, onSave, submitLabel, disabled = false, busy = false, suggested = [], withExample = false,
  withWorkflowInput = false, onCancel, onFlow, framed = true }) {
  const [form, setForm] = useState(() => docs ? { ...draft, doc_ids: pinnedIds(draft) } : draft);
  const set = (key, value) => setForm(previous => ({ ...previous, [key]: value }));
  const ready = form.name.trim() && (withWorkflowInput || form.system_prompt.trim());

  return <form className={'editor' + (framed ? ' card' : '')} onSubmit={event => {
    event.preventDefault();
    if (ready && !disabled && !busy) onSave({ ...form, name: form.name.trim(), description: form.description.trim(),
      system_prompt: withWorkflowInput ? form.system_prompt : form.system_prompt.trim() });
  }}>
    <fieldset disabled={disabled || busy} className="editor-body">
      <section className="editor-section">
        <h3>기본 정보</h3>
        <div className="form-grid">
          <Field label="이름" required><input required maxLength={100} value={form.name} onChange={event => set('name', event.target.value)} /></Field>
          <Field label="설명"><input maxLength={1000} value={form.description} placeholder="어떤 일을 하는 에이전트인지 한 줄로" onChange={event => set('description', event.target.value)} /></Field>
          <Field label="시스템 프롬프트" required={!withWorkflowInput} className="span-2" hint="에이전트가 지켜야 할 역할·말투·순서를 적습니다. 최대 4,000자.">
            <textarea required={!withWorkflowInput} maxLength={4000} rows={7} value={form.system_prompt} onChange={event => set('system_prompt', event.target.value)} /></Field>
          {withWorkflowInput && <Field label="에이전트에게 줄 입력" className="span-2" hint="{{last}} 앞 단계 결과 · {{input}} 시작 입력">
            <textarea maxLength={4000} rows={3} value={form.prompt ?? ''} placeholder="{{last}}" onChange={event => set('prompt', event.target.value)} /></Field>}
          {withExample && <Field label="요청 예시" className="span-2" hint="이 템플릿으로 만든 에이전트에게 보낼 만한 요청">
            <input maxLength={500} value={form.example ?? ''} onChange={event => set('example', event.target.value)} /></Field>}
        </div>
      </section>
      <section className="editor-section">
        <h3>도구 <small>관리자가 등록한 도구 중에서 고릅니다. 실제 실행 여부는 실행할 때 권한 정책이 판정합니다.</small></h3>
        {suggested.some(name => !form.tools.includes(name)) && <p className="notice warn"><CircleAlert size={15} aria-hidden="true" />
          <span><b>추천</b> 표시된 도구는 데이터를 등록·변경하거나 무언가를 보냅니다. 이 에이전트에 정말 필요한지 확인하고 직접 체크하세요.</span></p>}
        <ToolPicker tools={tools} selected={form.tools} suggested={suggested} onChange={value => set('tools', value)} />
      </section>
      {docs && <section className="editor-section">
        <h3>참고 문서 고정 <small>고정하면 이 에이전트는 그 문서 안에서만 찾고, 필요 등급은 고정 문서 중 가장 높은 등급입니다.</small></h3>
        <DocPicker docs={docs} pinned={draft.docs ?? []} selected={form.doc_ids ?? []} onChange={value => set('doc_ids', value)}
          hiddenCount={draft.hidden_doc_count ?? 0} serverGrade={draft.required_grade ?? 1} />
      </section>}
    </fieldset>
    {!disabled && <div className="editor-footer">
      {onCancel && <button type="button" className="btn" disabled={busy} onClick={onCancel}>취소</button>}
      {onFlow && <button type="button" className="btn" disabled={busy} title="지금 입력한 이름·프롬프트·도구로 워크플로를 만들어 노드로 고칩니다"
        onClick={() => onFlow({ ...form, name: form.name.trim(), description: form.description.trim() })}><Workflow size={15} />Flow로 커스텀</button>}
      <button className="btn btn-primary" disabled={!ready || busy}>{busy ? <Spinner size={15} /> : <Check size={15} />}{submitLabel}</button>
    </div>}
  </form>;
}
