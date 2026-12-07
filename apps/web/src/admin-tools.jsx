import React, { useEffect, useState } from 'react';
import { ToolCatalog } from './tool-visual';
import { t, tf } from './i18n';

function ToolControls({ tool, save }) {
  const [enabled, setEnabled] = useState(tool.enabled);
  const [saving, setSaving] = useState(false);
  const dirty = enabled !== tool.enabled;

  async function apply() {
    setSaving(true);
    try {
      await save(tool.name, { enabled });
    } finally {
      setSaving(false);
    }
  }

  return <div className="members-filters admin-tool-controls">
    <label>{t('상태')} <select aria-label={tf('{name} 상태', { name: tool.display_name })} value={enabled ? 'enabled' : 'disabled'} disabled={saving}
      onChange={event => setEnabled(event.target.value === 'enabled')}>
      <option value="enabled">{t('활성')}</option><option value="disabled">{t('비활성')}</option>
    </select></label>
    <button type="button" className="quiet" disabled={!dirty || saving} onClick={apply}>{saving ? t('저장 중') : t('저장')}</button>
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
      notify(tf('{name} 설정을 저장했습니다.', { name: updated.display_name }), 'ok');
    } catch (failure) {
      notify(failure.message);
    }
  }

  if (!tools) return <p role={error ? 'alert' : 'status'}>{error ?? t('도구를 불러오는 중입니다.')}</p>;
  return <ToolCatalog tools={tools} effectLabel={effectLabel} Badge={Badge} compact
    renderControls={tool => <ToolControls tool={tool} save={save} />} />;
}
