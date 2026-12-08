// 내 문서: 에이전트가 양식으로 만든 문서. 지우면 내 문서함에서만 빠진다 (서버는 지운 시각만 남김).
import React, { useCallback, useEffect, useState } from 'react';
import { FileText, FolderOpen, Trash2 } from 'lucide-react';
import { api } from '../../lib/api';
import { dateTime } from '../../lib/format';
import { DataTable, EmptyState, Loading, PageHeader, SearchInput, Spinner } from '../../ui';
import { useConfirm } from '../../ui/feedback';
import { DownloadButtons } from './DocumentDownloads';

export function DocumentsPage({ user, notify, canDownload, canDelete, description }) {
  const confirm = useConfirm();
  const [items, setItems] = useState(null);
  const [deleting, setDeleting] = useState('');
  const [query, setQuery] = useState('');
  const load = useCallback(async () => {
    try { setItems(await api(user, '/api/documents')); } catch (error) { notify(error.message); setItems([]); }
  }, [user, notify]);
  useEffect(() => { load(); }, [load]);

  async function remove(item) {
    if (!await confirm({ title: '문서 지우기', body: `"${item.title}" 문서를 내 문서함에서 지울까요?`, confirmLabel: '지우기', danger: true })) return;
    setDeleting(item.document_id);
    try {
      await api(user, '/api/documents/' + encodeURIComponent(item.document_id), { method: 'DELETE' });
      setItems(previous => previous.filter(other => other.document_id !== item.document_id));
      notify('문서를 지웠습니다.', 'ok');
    } catch (error) {
      notify(error.message);
    } finally {
      setDeleting('');
    }
  }

  const q = query.trim().toLowerCase();
  const visible = (items ?? []).filter(item => !q || item.title.toLowerCase().includes(q));
  return <div className="page">
    <PageHeader title="내 문서" description={description} />
    {items === null ? <Loading /> : !items.length ? <div className="card"><EmptyState icon={FolderOpen} title="만든 문서가 없습니다"
      description='채팅에서 "만기 대출 정리표" 에이전트에게 요청하면 문서가 여기에 쌓입니다.' /></div> : <>
      <div className="toolbar">
        <SearchInput value={query} onChange={setQuery} placeholder="문서 이름으로 검색" />
        <span className="spacer" /><span className="toolbar-count">전체 <strong>{items.length}</strong>개</span>
      </div>
      <DataTable label="내 문서" empty={`"${query.trim()}"에 맞는 문서가 없습니다.`} columns={[
        { key: 'title', title: '문서' }, { key: 'created', title: '만든 시각', width: 180 },
        { key: 'actions', title: '', width: canDelete ? 240 : 190, align: 'right' }]}
        rows={visible.map(item => <tr key={item.document_id}>
          <th scope="row"><span className="cell-with-icon"><span className="tool-icon doc" aria-hidden="true"><FileText size={15} /></span>{item.title}</span></th>
          <td className="muted">{dateTime(item.created_at)}</td>
          <td><div className="cell-actions">
            {canDownload && <DownloadButtons user={user} document={item} notify={notify} />}
            {canDelete && <button type="button" className="btn btn-icon btn-ghost btn-sm" disabled={!!deleting} onClick={() => remove(item)}
              aria-label={`${item.title} 지우기`} title="지우기">{deleting === item.document_id ? <Spinner size={14} /> : <Trash2 size={15} />}</button>}
          </div></td>
        </tr>)} />
    </>}
  </div>;
}
