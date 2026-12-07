// 서류가 나오는 모든 작업이 같은 내려받기 버튼을 쓴다 (도구 결과에 document_id 가 있으면 문서가 만들어진 것).
import React, { useState } from 'react';
import { Download, FileText } from 'lucide-react';
import { downloadDocument } from '../../lib/api';
import { Spinner } from '../../ui';

export const DOCUMENT_FORMATS = [{ id: 'pdf', label: 'PDF' }, { id: 'docx', label: 'DOCX' }];

export function DownloadButtons({ user, document, notify, size = 'btn-sm' }) {
  const [busy, setBusy] = useState('');
  async function get(format) {
    setBusy(format);
    try { await downloadDocument(user, document, format); } catch (error) { notify?.(error.message); } finally { setBusy(''); }
  }
  return <span className="download-buttons">{DOCUMENT_FORMATS.map(({ id, label }) =>
    <button key={id} type="button" className={'btn ' + size} disabled={!!busy} onClick={() => get(id)} aria-label={`${document.title} ${label}로 받기`}>
      {busy === id ? <Spinner size={14} /> : <Download size={14} />}{label}
    </button>)}</span>;
}

export function DocumentDownloads({ user, documents, notify }) {
  if (!documents?.length) return null;
  return <div className="doc-downloads">{documents.map(document => <div key={document.document_id} className="doc-download">
    <span className="doc-download-icon"><FileText size={16} aria-hidden="true" /></span>
    <span className="doc-download-title">{document.title}</span>
    <DownloadButtons user={user} document={document} notify={notify} />
  </div>)}</div>;
}
