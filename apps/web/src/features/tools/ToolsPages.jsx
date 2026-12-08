// 도구 목록(사용자)과 도구 관리(관리자: 도구별 활성 상태)
import React, { useEffect, useState } from 'react';
import { ErrorState, Loading, PageHeader, Switch } from '../../ui';
import { useConfirm } from '../../ui/feedback';
import { ToolCatalog } from './tool-visual';

export function ToolsPage({ tools, permissions, description }) {
  return <div className="page wide">
    <PageHeader title="도구 목록" description={description} />
    <ToolCatalog tools={tools} canSearch={permissions['tools.search']} canExpand={permissions['tools.detail']} />
  </div>;
}

export function AdminToolsPage({ request, notify, description }) {
  const confirm = useConfirm();
  const [tools, setTools] = useState(null);
  const [error, setError] = useState(null);
  const [saving, setSaving] = useState(null);

  useEffect(() => {
    const controller = new AbortController();
    request('', { signal: controller.signal }).then(items => {
      if (!controller.signal.aborted) setTools(items);
    }).catch(failure => {
      if (!controller.signal.aborted) setError(failure.message);
    });
    return () => controller.abort();
  }, [request]);

  async function toggle(tool, enabled) {
    if (!enabled && !await confirm({ title: '도구 끄기', body: `'${tool.display_name}' 도구를 끌까요?\n이 도구를 쓰는 에이전트는 실행할 때 이 도구를 쓸 수 없습니다.`, confirmLabel: '끄기', danger: true })) return;
    setSaving(tool.name);
    try {
      const updated = await request('/' + encodeURIComponent(tool.name), { method: 'PUT', body: { enabled } });
      setTools(previous => previous.map(item => item.name === tool.name ? updated : item));
      notify(`${updated.display_name}을(를) ${enabled ? '켰습니다' : '껐습니다'}.`, 'ok');
    } catch (failure) {
      notify(failure.message);
    } finally {
      setSaving(null);
    }
  }

  return <div className="page wide">
    <PageHeader title="도구 관리" description={description} />
    {error ? <ErrorState message={error} /> : !tools ? <Loading /> : <ToolCatalog tools={tools}
      renderControls={tool => <Switch checked={tool.enabled} disabled={saving !== null} busy={saving === tool.name}
        label={`${tool.display_name} ${tool.enabled ? '끄기' : '켜기'}`} onChange={value => toggle(tool, value)} />} />}
  </div>;
}
