import React, { useEffect, useState } from 'react';
import { ToolCatalog } from './tool-visual';

function ToolControls({ tool, save }) {
  const [grade, setGrade] = useState(tool.min_grade);
  const [enabled, setEnabled] = useState(tool.enabled);
  const [saving, setSaving] = useState(false);
  const dirty = grade !== tool.min_grade || enabled !== tool.enabled;

  async function apply() {
    setSaving(true);
    try {
      await save(tool.name, { min_grade: grade, enabled });
    } finally {
      setSaving(false);
    }
  }

  return <div className="members-filters admin-tool-controls">
    <label>최소 등급 <select aria-label={`${tool.display_name} 최소 등급`} value={grade} disabled={saving}
      onChange={event => setGrade(Number(event.target.value))}>
      {[1, 2, 3, 4, 5].map(value => <option key={value} value={value}>{value}등급</option>)}
    </select></label>
    <label>상태 <select aria-label={`${tool.display_name} 상태`} value={enabled ? 'enabled' : 'disabled'} disabled={saving}
      onChange={event => setEnabled(event.target.value === 'enabled')}>
      <option value="enabled">활성</option><option value="disabled">비활성</option>
    </select></label>
    <button type="button" className="quiet" disabled={!dirty || saving} onClick={apply}>{saving ? '저장 중' : '저장'}</button>
  </div>;
}

export function AdminTools({ request, effectLabel, Badge, notify }) {
  const [tools, setTools] = useState(null);
  const [error, setError] = useState(null);

  useEffect(() => {
    const controller = new AbortController();
    request('', { signal: controller.signal }).then(items => {
      if (!controller.signal.aborted) setTools(items);
    }).catch(failure => {
      if (!controller.signal.aborted) setError(failure.message);
    });
    return () => controller.abort();
  }, [request]);

  async function save(name, values) {
    try {
      const updated = await request('/' + encodeURIComponent(name), { method: 'PUT', body: values });
      setTools(previous => previous.map(tool => tool.name === name ? updated : tool));
      notify(`${updated.display_name} 설정을 저장했습니다.`, 'ok');
    } catch (failure) {
      notify(failure.message);
    }
  }

  if (!tools) return <p role={error ? 'alert' : 'status'}>{error ?? '도구를 불러오는 중입니다.'}</p>;
  return <ToolCatalog tools={tools} effectLabel={effectLabel} Badge={Badge} compact
    renderControls={tool => <ToolControls tool={tool} save={save} />} />;
}
