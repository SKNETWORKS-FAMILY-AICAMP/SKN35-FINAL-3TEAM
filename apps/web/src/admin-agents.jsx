import React, { useEffect, useState } from 'react';

const grades = [1, 2, 3, 4, 5];
const scopes = { personal: '개인', dept: '부서 공유', company: '전사 공유' };

export function AdminAgents({ request, changeStatus }) {
  const [agents, setAgents] = useState(null);
  const [search, setSearch] = useState('');
  const [department, setDepartment] = useState('');
  const [grade, setGrade] = useState('');
  const [scope, setScope] = useState('');
  const [drafts, setDrafts] = useState({});
  const [saving, setSaving] = useState(null);
  const [feedback, setFeedback] = useState(null);

  useEffect(() => {
    const controller = new AbortController();
    request('', { signal: controller.signal }).then(items => {
      if (!controller.signal.aborted) setAgents(items);
    }).catch(error => {
      if (!controller.signal.aborted) setFeedback({ text: error.message, tone: 'error' });
    });
    return () => controller.abort();
  }, [request]);

  async function save(agent, minGrade) {
    const id = agent.agent_id;
    setSaving(id);
    setFeedback(null);
    try {
      const updated = await request(`/${encodeURIComponent(id)}/grade`, {
        method: 'PATCH', body: { min_grade: minGrade },
      });
      setAgents(previous => previous.map(item => item.agent_id === id ? updated : item));
      setDrafts(previous => {
        const next = { ...previous };
        delete next[id];
        return next;
      });
      setFeedback({ text: `${updated.name}의 최소 등급을 ${updated.min_grade}등급으로 저장했습니다.`, tone: 'ok' });
    } catch (error) {
      setFeedback({ text: error.message, tone: 'error' });
    } finally {
      setSaving(null);
    }
  }

  async function toggle(agent) {
    const id = agent.agent_id;
    const enable = agent.status !== 'active';
    setSaving(id);
    setFeedback(null);
    try {
      const updated = await changeStatus(id, enable);
      setAgents(previous => previous.map(item => item.agent_id === id ? { ...item, status: updated.status } : item));
      setFeedback({ text: `${agent.name}을(를) ${enable ? '활성화' : '비활성화'}했습니다.`, tone: 'ok' });
    } catch (error) {
      setFeedback({ text: error.message, tone: 'error' });
    } finally {
      setSaving(null);
    }
  }

  if (!agents) return <p role={feedback ? 'alert' : 'status'}>{feedback?.text ?? '에이전트를 불러오는 중입니다.'}</p>;

  const deptKey = agent => String(agent.owner_dept_id ?? 'unassigned');
  const deptName = agent => agent.owner_dept_name ?? (agent.owner_dept_id == null ? '미지정' : `부서 ${agent.owner_dept_id}`);
  const departments = [...new Map(agents.map(agent => [deptKey(agent), deptName(agent)]))]
    .sort((a, b) => a[1].localeCompare(b[1], 'ko', { numeric: true }));
  const keyword = search.trim().toLocaleLowerCase();
  const visible = agents.filter(agent =>
    (!department || deptKey(agent) === department) &&
    (!grade || String(agent.min_grade) === grade) &&
    (!scope || agent.scope === scope) &&
    (!keyword || [agent.name, agent.description, agent.owner_name, agent.owner_user_id]
      .some(value => value?.toLocaleLowerCase().includes(keyword)))
  );

  return <section className="panel members-directory" aria-label="전체 에이전트">
    <div className="members-toolbar">
      <p className="members-count" role="status">전체 <strong>{agents.length}개</strong>
        {visible.length !== agents.length && <> 중 <strong>{visible.length}개</strong> 표시</>}
      </p>
      <div className="members-filters admin-agent-filters">
        <label>검색 <input type="search" placeholder="이름, 설명, 만든 사람" value={search} onChange={event => setSearch(event.target.value)} /></label>
        <label>부서 <select value={department} onChange={event => setDepartment(event.target.value)}>
          <option value="">전체 부서</option>
          {departments.map(([id, name]) => <option key={id} value={id}>{name}</option>)}
        </select></label>
        <label>최소 등급 <select value={grade} onChange={event => setGrade(event.target.value)}>
          <option value="">전체 등급</option>
          {grades.map(value => <option key={value} value={value}>{value}등급</option>)}
        </select></label>
        <label>공유 범위 <select value={scope} onChange={event => setScope(event.target.value)}>
          <option value="">전체 범위</option>
          {Object.entries(scopes).map(([id, name]) => <option key={id} value={id}>{name}</option>)}
        </select></label>
      </div>
    </div>
    {feedback && <p role={feedback.tone === 'error' ? 'alert' : 'status'} className={`notice ${feedback.tone}`}>{feedback.text}</p>}
    <div className="members-table admin-agent-table">
      <table>
        <thead><tr><th>에이전트</th><th>만든 사람</th><th>부서</th><th>공유 범위</th><th>상태</th><th>최소 등급</th></tr></thead>
        <tbody>
          {!visible.length && <tr><td colSpan={6} className="members-empty">표시할 에이전트가 없습니다.</td></tr>}
          {visible.map(agent => {
            const id = agent.agent_id;
            const minGrade = drafts[id] ?? agent.min_grade;
            return <tr key={id}>
              <th scope="row">{agent.name}{agent.description && <small>{agent.description}</small>}</th>
              <td>{agent.owner_name ?? agent.owner_user_id}</td>
              <td>{deptName(agent)}</td>
              <td>{scopes[agent.scope]}</td>
              <td><div className="admin-agent-status">
                <span>{agent.status === 'active' ? '사용 중' : '비활성'}</span>
                <button type="button" className="quiet" disabled={saving !== null} onClick={() => toggle(agent)}>
                  {agent.status === 'active' ? '비활성화' : '활성화'}
                </button>
              </div></td>
              <td><div className="members-filters admin-agent-grade">
                <select aria-label={`${agent.name} 최소 등급`} value={minGrade} disabled={saving === id}
                  onChange={event => setDrafts(previous => ({ ...previous, [id]: Number(event.target.value) }))}>
                  {grades.map(value => <option key={value} value={value}>{value}등급</option>)}
                </select>
                <button type="button" className="quiet" disabled={saving !== null || minGrade === agent.min_grade}
                  onClick={() => save(agent, minGrade)}>{saving === id ? '저장 중' : '저장'}</button>
              </div></td>
            </tr>;
          })}
        </tbody>
      </table>
    </div>
  </section>;
}
