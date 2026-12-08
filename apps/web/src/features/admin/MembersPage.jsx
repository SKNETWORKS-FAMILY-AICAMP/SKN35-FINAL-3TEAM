// 구성원: 부서·직급·권한 등급을 표에서 바로 고치고 줄마다 저장. '개별 권한'은 오른쪽 창에서 등급 기본값과 다른 예외를 정한다.
import React, { useEffect, useState } from 'react';
import { ShieldCheck } from 'lucide-react';
import { GRADES } from '../../lib/format';
import { Badge, DataTable, Drawer, ErrorState, Loading, PageHeader, SearchInput, Spinner } from '../../ui';
import { useConfirm } from '../../ui/feedback';
import { featuresOf, permissionKey } from './permission-features';

const positions = ['관리자', '대표', '사장', '부사장', '전무', '상무', '이사', '본부장', '부서장',
  '부장', '팀장', '차장', '과장', '대리', '주임', '사원', '인턴'];
const positionOrder = position => { const index = positions.indexOf(position?.trim()); return index < 0 ? positions.length : index; };
const MODES = [['inherit', '등급 기본값'], ['allow', '개별 허용'], ['deny', '개별 차단']];

function MemberPermissions({ member, pages, request, notify, onClose }) {
  const [data, setData] = useState(null);
  const [error, setError] = useState('');
  const [saving, setSaving] = useState('');
  const path = `/${encodeURIComponent(member.user_id)}/permissions`;

  useEffect(() => {
    let active = true;
    request(path).then(result => { if (active) setData(result); })
      .catch(problem => { if (active) setError(problem.message); });
    return () => { active = false; };
  }, [path, request]);

  async function change(key, mode) {
    setSaving(key);
    try {
      setData(await request(`${path}/${key}`, { method: 'PUT', body: { mode } }));
      notify('개별 권한을 저장했습니다.', 'ok');
    } catch (problem) {
      notify(problem.message);
    } finally {
      setSaving('');
    }
  }

  return <Drawer width={720} title="개별 권한" busy={!!saving} onClose={onClose}
    subtitle={`${member.name} · ${member.dept_name} · ${data?.security_grade ?? member.security_grade}등급`}>
    {error ? <ErrorState message={error} /> : !data ? <Loading rows={6} /> : <>
      {!data.editable && <p className="notice lock"><ShieldCheck size={15} aria-hidden="true" /><span>관리자 계정은 역할에 지정된 권한을 사용합니다.</span></p>}
      <p className="muted">등급 기본값은 '권한 설정'에서 정한 값입니다. 개별 허용·차단은 이 구성원에게만 적용됩니다.</p>
      <div className="table-wrap"><table className="table member-perm-table">
        <thead><tr><th scope="col">페이지 · 기능</th><th scope="col">등급 기본값</th><th scope="col">적용</th><th scope="col">개별 예외</th></tr></thead>
        {pages.map(page => <tbody key={page.id}>{featuresOf(page.id).map(([feature, label]) => {
          const key = permissionKey(page.id, feature);
          const item = data.permissions[key];
          if (!item) return null;
          return <tr key={key} className={(feature ? 'feature-row' : 'page-row') + (item.mode !== 'inherit' ? ' dirty' : '')}>
            <th scope="row">{feature ? <span className="feature-name">{label}</span> : <span className="page-name"><page.icon size={15} aria-hidden="true" />{page.name}</span>}</th>
            <td><Badge tone={item.default_allowed ? '' : 'outline'}>{item.default_allowed ? '허용' : '차단'}</Badge></td>
            <td><Badge tone={item.allowed ? 'ok' : 'off'}>{item.allowed ? '허용' : '차단'}</Badge></td>
            <td>{data.editable ? <span className="cell-with-icon">
              <select className="select select-sm" value={item.mode} disabled={!!saving} aria-label={`${page.name} ${label} 개별 예외`}
                onChange={event => change(key, event.target.value)}>{MODES.map(([value, text]) => <option key={value} value={value}>{text}</option>)}</select>
              {saving === key && <Spinner size={14} />}</span> : <span className="muted">관리자 역할</span>}</td>
          </tr>;
        })}</tbody>)}
      </table></div>
    </>}
  </Drawer>;
}

export function MembersPage({ request, loadDepartments, pages, notify, description }) {
  const confirm = useConfirm();
  const [members, setMembers] = useState(null);
  const [departments, setDepartments] = useState([]);
  const [error, setError] = useState('');
  const [saving, setSaving] = useState(null);
  const [drafts, setDrafts] = useState({});
  const [query, setQuery] = useState('');
  const [departmentFilter, setDepartmentFilter] = useState('');
  const [gradeFilter, setGradeFilter] = useState('');
  const [permissionMember, setPermissionMember] = useState(null);

  useEffect(() => {
    let current = true;
    Promise.all([request(), loadDepartments()]).then(([items, options]) => {
      if (!current) return;
      setMembers(items);
      setDepartments(options.sort((a, b) => a.dept_name.localeCompare(b.dept_name, 'ko', { numeric: true }) || a.dept_id - b.dept_id));
    }).catch(problem => { if (current) setError(problem.message); });
    return () => { current = false; };
  }, [request, loadDepartments]);

  const edit = (member, changes) => setDrafts(previous => ({ ...previous, [member.user_id]: { ...previous[member.user_id], ...changes } }));

  async function save(member, values) {
    const department = departments.find(item => item.dept_id === values.dept_id);
    if (!await confirm({ title: '구성원 정보 저장', confirmLabel: '저장',
      body: `‘${member.name}’님의 정보를 다음과 같이 저장할까요?\n${department?.dept_name ?? member.dept_name} · ${values.position || '직급 미등록'} · ${values.security_grade}등급` })) return;
    const id = member.user_id;
    setSaving(id);
    try {
      const result = await request(`/${encodeURIComponent(id)}`, { method: 'PATCH', body: values });
      setMembers(previous => previous.map(item => item.user_id === id ? result : item));
      setDrafts(previous => { const next = { ...previous }; delete next[id]; return next; });
      notify(`${member.name}님의 정보를 저장했습니다.`, 'ok');
    } catch (problem) {
      notify(problem.message);
    } finally {
      setSaving(null);
    }
  }

  const header = <PageHeader title="구성원" description={description} />;
  if (error) return <div className="page wide">{header}<ErrorState message={error} /></div>;
  if (!members) return <div className="page wide">{header}<Loading rows={5} /></div>;
  const q = query.trim().toLowerCase();
  const visible = members.filter(member =>
    (!departmentFilter || String(member.dept_id) === departmentFilter) &&
    (!gradeFilter || String(member.security_grade) === gradeFilter) &&
    (!q || `${member.name} ${member.user_id}`.toLowerCase().includes(q)))
    .sort((a, b) => positionOrder(a.position) - positionOrder(b.position) || a.name.localeCompare(b.name, 'ko'));

  return <div className="page wide">
    {header}
    <div className="toolbar">
      <SearchInput value={query} onChange={setQuery} placeholder="이름·사번으로 검색" />
      <select className="select" aria-label="부서" value={departmentFilter} onChange={event => setDepartmentFilter(event.target.value)}>
        <option value="">전체 부서</option>{departments.map(dept => <option key={dept.dept_id} value={dept.dept_id}>{dept.dept_name}</option>)}
      </select>
      <select className="select" aria-label="권한 등급" value={gradeFilter} onChange={event => setGradeFilter(event.target.value)}>
        <option value="">전체 등급</option>{GRADES.map(grade => <option key={grade} value={grade}>{grade}등급</option>)}
      </select>
      <span className="spacer" />
      <span className="toolbar-count" role="status">전체 <strong>{members.length}</strong>명{(q || departmentFilter || gradeFilter) && <> 중 <strong>{visible.length}</strong>명</>}</span>
    </div>
    <DataTable label="구성원 목록과 권한 설정" empty="조건에 맞는 구성원이 없습니다." columns={[
      { key: 'name', title: '이름' }, { key: 'dept', title: '부서', width: 180 }, { key: 'position', title: '직급', width: 150 },
      { key: 'grade', title: '권한 등급', width: 130 }, { key: 'actions', title: '', width: 190, align: 'right' }]}
      rows={visible.map(member => {
        const { dept_id, position, security_grade } = { ...member, ...drafts[member.user_id] };
        const normalized = position?.trim() || null;
        const changed = dept_id !== member.dept_id || normalized !== member.position || security_grade !== member.security_grade;
        return <tr key={member.user_id} className={changed ? 'dirty' : ''}>
          <th scope="row"><span className="cell-with-icon"><span className="avatar sm" aria-hidden="true">{member.name.charAt(0)}</span>
            <span>{member.name}<span className="cell-sub">{member.user_id}</span></span></span></th>
          <td><select className="select" aria-label={`${member.name} 부서`} value={dept_id} disabled={saving !== null}
            onChange={event => edit(member, { dept_id: Number(event.target.value) })}>
            {departments.map(dept => <option key={dept.dept_id} value={dept.dept_id}>{dept.dept_name}</option>)}</select></td>
          <td><input className="input" aria-label={`${member.name} 직급`} placeholder="직급 미등록" maxLength={50} value={position ?? ''}
            disabled={saving !== null} onChange={event => edit(member, { position: event.target.value })} /></td>
          <td><select className="select" aria-label={`${member.name} 권한 등급`} value={security_grade} disabled={saving !== null}
            onChange={event => edit(member, { security_grade: Number(event.target.value) })}>
            {GRADES.map(value => <option key={value} value={value}>{value}등급</option>)}</select></td>
          <td><div className="cell-actions">
            <button type="button" className="btn btn-sm" disabled={saving !== null} aria-label={`${member.name} 개별 권한`}
              onClick={() => setPermissionMember(member)}><ShieldCheck size={14} />개별 권한</button>
            <button type="button" className={'btn btn-sm' + (changed ? ' btn-primary' : '')} disabled={saving !== null || !changed}
              onClick={() => save(member, { dept_id, position: normalized, security_grade })}>{saving === member.user_id ? '저장 중…' : '저장'}</button>
          </div></td>
        </tr>;
      })} />
    {permissionMember && <MemberPermissions member={permissionMember} pages={pages} request={request} notify={notify}
      onClose={() => setPermissionMember(null)} />}
  </div>;
}
