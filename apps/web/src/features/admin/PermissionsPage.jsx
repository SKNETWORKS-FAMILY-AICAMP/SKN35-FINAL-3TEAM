// 권한 설정: 페이지·기능(행) × 권한 등급(열) 체크 표. 바꾼 칸은 표시해 두었다가 한 번에 저장한다.
// 모든 등급을 해제하면 그 항목은 사용자에게 숨겨진다.
import React, { useEffect, useState } from 'react';
import { CircleAlert, RotateCcw, Save } from 'lucide-react';
import { GRADES } from '../../lib/format';
import { ErrorState, Loading, PageHeader, Segmented, Spinner } from '../../ui';
import { featuresOf, permissionKey } from './permission-features';

const same = (a = [], b = []) => [...a].sort().join() === [...b].sort().join();

export function PermissionsPage({ pages, request, notify, description }) {
  const [rules, setRules] = useState(null);
  const [draft, setDraft] = useState({});
  const [error, setError] = useState('');
  const [saving, setSaving] = useState(false);
  const [pageFilter, setPageFilter] = useState('');

  useEffect(() => {
    let current = true;
    request().then(data => { if (current) setRules(data); })
      .catch(problem => { if (current) setError(problem.message); });
    return () => { current = false; };
  }, [request]);

  const value = key => draft[key] ?? rules?.[key] ?? [];
  const changed = rules ? Object.keys(draft).filter(key => !same(draft[key], rules[key])) : [];

  function toggle(key, grade, on) {
    const next = on ? [...value(key), grade] : value(key).filter(item => item !== grade);
    setDraft(previous => ({ ...previous, [key]: next.sort() }));
  }
  function toggleRow(key) {
    const all = value(key).length === GRADES.length;
    setDraft(previous => ({ ...previous, [key]: all ? [] : [...GRADES] }));
  }

  async function save() {
    setSaving(true);
    let done = 0;
    try {
      for (const key of changed) {
        const saved = await request('/' + key, { method: 'PUT', body: { grades: draft[key] } });
        setRules(previous => ({ ...previous, [key]: saved }));
        done += 1;
      }
      setDraft({});
      notify(`권한 ${done}건을 저장했습니다.`, 'ok');
    } catch (problem) {
      notify(`${done}건 저장 후 멈췄습니다. ${problem.message}`);
    } finally {
      setSaving(false);
    }
  }

  const header = <PageHeader title="권한 설정" description={description} />;
  if (error) return <div className="page wide">{header}<ErrorState message={error} /></div>;
  if (!rules) return <div className="page wide">{header}<Loading rows={6} /></div>;

  const shown = pages.filter(page => !pageFilter || page.id === pageFilter);
  return <div className="page wide">
    {header}
    <div className="toolbar">
      <Segmented label="페이지" value={pageFilter} onChange={setPageFilter}
        items={[{ key: '', label: '전체' }, ...pages.map(page => ({ key: page.id, label: page.name }))]} />
    </div>
    <div className="table-wrap permission-matrix">
      <table className="table">
        <thead><tr><th scope="col">페이지 · 기능</th>
          {GRADES.map(grade => <th key={grade} scope="col" className="grade-col">{grade}등급</th>)}
          <th scope="col" className="grade-col">전체</th></tr></thead>
        {shown.map(page => <tbody key={page.id}>
          {featuresOf(page.id).map(([feature, label]) => {
            const key = permissionKey(page.id, feature);
            const grades = value(key);
            const dirty = draft[key] && !same(draft[key], rules[key]);
            const pageGrades = value(page.id);
            const blocked = feature && grades.filter(grade => !pageGrades.includes(grade));
            const needsReceived = (feature === 'approve' || feature === 'reject') && grades.filter(grade => !value(`${page.id}.received`).includes(grade));
            return <tr key={key} className={(feature ? 'feature-row' : 'page-row') + (dirty ? ' dirty' : '')}>
              <th scope="row">
                {feature ? <span className="feature-name">{label}</span> : <span className="page-name"><page.icon size={16} aria-hidden="true" />{page.name}<small>페이지 보기</small></span>}
                {blocked?.length > 0 && <span className="cell-sub warn-text"><CircleAlert size={12} aria-hidden="true" />{blocked.join('·')}등급은 페이지 보기가 꺼져 있어 쓸 수 없습니다.</span>}
                {needsReceived?.length > 0 && <span className="cell-sub warn-text"><CircleAlert size={12} aria-hidden="true" />{needsReceived.join('·')}등급은 받은 요청 확인 권한도 필요합니다.</span>}
              </th>
              {GRADES.map(grade => <td key={grade} className="grade-col">
                <input type="checkbox" checked={grades.includes(grade)} disabled={saving}
                  aria-label={`${page.name} ${label} ${grade}등급 허용`} onChange={event => toggle(key, grade, event.target.checked)} />
              </td>)}
              <td className="grade-col"><button type="button" className="btn btn-sm btn-ghost" disabled={saving} onClick={() => toggleRow(key)}>
                {grades.length === GRADES.length ? '모두 해제' : '모두 허용'}</button></td>
            </tr>;
          })}
        </tbody>)}
      </table>
    </div>
    {changed.length > 0 && <div className="save-bar" role="status">
      <span><strong>{changed.length}건</strong> 바뀜 · 저장해야 사용자에게 적용됩니다.</span>
      <button type="button" className="btn" disabled={saving} onClick={() => setDraft({})}><RotateCcw size={15} />되돌리기</button>
      <button type="button" className="btn btn-primary" disabled={saving} onClick={save}>{saving ? <Spinner size={15} /> : <Save size={15} />}변경사항 저장</button>
    </div>}
  </div>;
}
