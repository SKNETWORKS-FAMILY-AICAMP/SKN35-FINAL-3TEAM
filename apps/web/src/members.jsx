import React, { useEffect, useState } from 'react';
import { MemberPermissionPanel } from './page-permissions';
import { t, tc, tf } from './i18n';

const memberPositions = ['관리자', '대표', '사장', '부사장', '전무', '상무', '이사', '본부장', '부서장',
  '부장', '팀장', '차장', '과장', '대리', '주임', '사원', '인턴'];
const grades = [1, 2, 3, 4, 5];

function positionOrder(position) {
  const index = memberPositions.indexOf(position?.trim());
  return index < 0 ? memberPositions.length : index;
}

// 번역된 문구의 {자리}에 JSX 값을 넣는다 (굵은 숫자처럼 문구 안 꾸밈을 지키려고).
function rich(text, values) {
  return t(text).split(/(\{\w+\})/).map((part, index) => {
    const key = part.match(/^\{(\w+)\}$/)?.[1];
    return <React.Fragment key={index}>{key && key in values ? values[key] : part}</React.Fragment>;
  });
}

export function MembersPage({ request, loadDepartments, pages, mode = 'directory' }) {
  const [members, setMembers] = useState(null);
  const [departments, setDepartments] = useState([]);
  const [feedback, setFeedback] = useState(null);
  const [saving, setSaving] = useState(null);
  const [drafts, setDrafts] = useState({});
  const [departmentFilter, setDepartmentFilter] = useState('');
  const [gradeFilter, setGradeFilter] = useState('');
  const [permissionMember, setPermissionMember] = useState(null);
  const canEditProfile = mode === 'profile';

  useEffect(() => {
    let current = true;
    Promise.all([request(), loadDepartments()]).then(([items, options]) => {
      if (current) {
        setMembers(items);
        setDepartments(options.sort((a, b) => a.dept_name.localeCompare(b.dept_name, 'ko', { numeric: true }) || a.dept_id - b.dept_id));
      }
    })
      .catch(error => { if (current) setFeedback({ text: error.message, tone: 'error' }); });
    return () => { current = false; };
  }, [request, loadDepartments]);

  function edit(member, changes) {
    setDrafts(previous => ({ ...previous, [member.user_id]: { ...previous[member.user_id], ...changes } }));
  }

  async function save(member, values) {
    const id = member.user_id;
    if (!window.confirm(tf('‘{name}’님의 변경사항을 저장할까요?', { name: member.name }))) return;
    setSaving(id);
    setFeedback(null);
    try {
      const result = await request(`/${encodeURIComponent(id)}`, { method: 'PATCH', body: values });
      setMembers(previous => previous.map(item => item.user_id === id ? result : item));
      setDrafts(previous => {
        const updated = { ...previous };
        delete updated[id];
        return updated;
      });
      setFeedback({ text: tf('{name}님의 정보를 저장했습니다.', { name: member.name }), tone: 'ok' });
    } catch (error) {
      setFeedback({ text: error.message, tone: 'error' });
    } finally {
      setSaving(null);
    }
  }

  if (!members) return <p role={feedback ? 'alert' : 'status'}>{feedback?.text ?? t('구성원을 불러오는 중입니다.')}</p>;
  if (!members.length) return <p>{t('등록된 구성원이 없습니다.')}</p>;
  const visibleMembers = members.filter(member =>
    (!departmentFilter || member.dept_ids.some(id => String(id) === departmentFilter)) &&
    (!gradeFilter || String(member.security_grade) === gradeFilter)
  ).sort((a, b) => positionOrder(a.position) - positionOrder(b.position) || a.name.localeCompare(b.name, 'ko'));
  const total = <strong>{tf('{n}명', { n: members.length })}</strong>;
  const shown = <strong>{tf('{n}명', { n: visibleMembers.length })}</strong>;

  return <section className="panel members-directory" aria-label={t('등록된 구성원')}>
    <div className="members-toolbar">
      <p className="members-count" role="status">
        {departmentFilter || gradeFilter ? rich('전체 {total} 중 {shown} 표시', { total, shown }) : rich('전체 {total}', { total })}
      </p>
      <div className="members-filters">
        <label>{t('부서')} <select value={departmentFilter} onChange={event => setDepartmentFilter(event.target.value)}>
          <option value="">{t('전체 부서')}</option>
          {departments.map(dept => <option key={dept.dept_id} value={dept.dept_id}>{dept.dept_name}</option>)}
        </select></label>
        <label>{t('권한 등급')} <select value={gradeFilter} onChange={event => setGradeFilter(event.target.value)}>
          <option value="">{t('전체 등급')}</option>
          {grades.map(grade => <option key={grade} value={grade}>{tf('{n}등급', { n: grade })}</option>)}
        </select></label>
      </div>
    </div>
    {feedback && <p role="status" className={`notice ${feedback.tone}`}>{feedback.text}</p>}
    <div className={`members-table${mode !== 'directory' ? ' member-permission-table' : ''}`}>
      <table aria-label={t('구성원 목록')}>
        <thead><tr><th scope="col">{t('이름')}</th><th scope="col">{t('부서')}</th><th scope="col">{t('직급')}</th><th scope="col">{t('권한 등급')}</th>
          {mode !== 'directory' && <th scope="col">{tc('관리', 'column')}</th>}</tr></thead>
        <tbody>{visibleMembers.map(member => {
          const { dept_ids, position, security_grade } = { ...member, ...drafts[member.user_id] };
          const normalizedPosition = position?.trim() || null;
          const values = { position: normalizedPosition, security_grade };
          const changes = Object.fromEntries(Object.entries(values).filter(([key, value]) => value !== member[key]));
          if (dept_ids.length !== member.dept_ids.length || dept_ids.some(id => !member.dept_ids.includes(id))) changes.dept_ids = dept_ids;
          return <tr key={member.user_id}>
            <th scope="row">{member.name}<small className="knowledge-admin-meta">{member.user_id}</small></th>
            <td>{canEditProfile ? <fieldset className="member-department-options" aria-label={tf('{name} 소속 부서', { name: member.name })}
              disabled={saving !== null}>
              {departments.map(dept => <label key={dept.dept_id}>
                <input type="checkbox" checked={dept_ids.includes(dept.dept_id)} onChange={event =>
                  edit(member, { dept_ids: event.target.checked ? [...dept_ids, dept.dept_id] : dept_ids.filter(id => id !== dept.dept_id) })
                } />{dept.dept_name}
              </label>)}
              {!dept_ids.length && <small className="muted">{t('부서를 하나 이상 선택해 주세요.')}</small>}
            </fieldset> : member.dept_names.join(', ')}</td>
            <td>{canEditProfile ? <input aria-label={tf('{name} 직급', { name: member.name })} placeholder={t('직급 미등록')} maxLength={50} value={position ?? ''}
              disabled={saving !== null} onChange={event => edit(member, { position: event.target.value })} /> : member.position || '—'}</td>
            <td>{canEditProfile ? <select aria-label={tf('{name} 권한 등급', { name: member.name })} value={security_grade} disabled={saving !== null}
              onChange={event => edit(member, { security_grade: Number(event.target.value) })}>
                {grades.map(value => <option key={value} value={value}>{tf('{n}등급', { n: value })}</option>)}
            </select> : tf('{n}등급', { n: member.security_grade })}</td>
            {mode !== 'directory' && <td><div className="member-row-actions">
              <button type="button" className="quiet" disabled={saving !== null}
                aria-label={tf('{name} 개별 권한', { name: member.name })} onClick={() => setPermissionMember(member)}>{t('개별 권한')}</button>
              <button type="button" className="quiet" disabled={saving !== null || !dept_ids.length || !Object.keys(changes).length}
                onClick={() => save(member, changes)}>
                {saving === member.user_id ? t('저장 중…') : t('저장')}</button>
            </div></td>}
          </tr>;
        })}
        {!visibleMembers.length && <tr><td colSpan={mode === 'directory' ? 4 : 5} className="members-empty">{t('선택한 조건에 맞는 구성원이 없습니다.')}</td></tr>}
        </tbody>
      </table>
    </div>
    {permissionMember && <MemberPermissionPanel member={permissionMember} pages={pages} request={request}
      onClose={() => setPermissionMember(null)} />}
  </section>;
}
