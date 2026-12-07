import React, { useEffect, useState } from 'react';
import { t, tf } from './i18n';

// 필요 등급은 관리자가 정하지 않는다: 에이전트에 고정된 문서 등급 중 가장 높은 값 (2026-12-03 문서 중심 권한).

const grades = [1, 2, 3, 4, 5];
const scopes = { personal: '개인', dept: '부서 공유', company: '전사 공유' };

// 번역된 문구의 {자리}에 JSX 값을 넣는다 (굵은 숫자처럼 문구 안 꾸밈을 지키려고).
function rich(text, values) {
  return t(text).split(/(\{\w+\})/).map((part, index) => {
    const key = part.match(/^\{(\w+)\}$/)?.[1];
    return <React.Fragment key={index}>{key && key in values ? values[key] : part}</React.Fragment>;
  });
}

export function AdminAgents({ request, changeStatus }) {
  const [agents, setAgents] = useState(null);
  const [search, setSearch] = useState('');
  const [department, setDepartment] = useState('');
  const [grade, setGrade] = useState('');
  const [scope, setScope] = useState('');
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

  async function toggle(agent) {
    const id = agent.agent_id;
    const enable = agent.status !== 'active';
    setSaving(id);
    setFeedback(null);
    try {
      const updated = await changeStatus(id, enable);
      setAgents(previous => previous.map(item => item.agent_id === id ? { ...item, status: updated.status } : item));
      setFeedback({ text: tf(enable ? '{name}을(를) 활성화했습니다.' : '{name}을(를) 비활성화했습니다.', { name: agent.name }), tone: 'ok' });
    } catch (error) {
      setFeedback({ text: error.message, tone: 'error' });
    } finally {
      setSaving(null);
    }
  }

  if (!agents) return <p role={feedback ? 'alert' : 'status'}>{feedback?.text ?? t('에이전트를 불러오는 중입니다.')}</p>;

  const deptKey = agent => String(agent.owner_dept_id ?? 'unassigned');
  const deptName = agent => agent.owner_dept_name ?? (agent.owner_dept_id == null ? t('미지정') : tf('부서 {id}', { id: agent.owner_dept_id }));
  const departments = [...new Map(agents.map(agent => [deptKey(agent), deptName(agent)]))]
    .sort((a, b) => a[1].localeCompare(b[1], 'ko', { numeric: true }));
  const keyword = search.trim().toLocaleLowerCase();
  const visible = agents.filter(agent =>
    (!department || deptKey(agent) === department) &&
    (!grade || String(agent.required_grade) === grade) &&
    (!scope || agent.scope === scope) &&
    (!keyword || [agent.name, agent.description, agent.owner_name, agent.owner_user_id]
      .some(value => value?.toLocaleLowerCase().includes(keyword)))
  );
  const total = <strong>{tf('{n}개', { n: agents.length })}</strong>;
  const shown = <strong>{tf('{n}개', { n: visible.length })}</strong>;

  return <section className="panel members-directory" aria-label={t('전체 에이전트')}>
    <div className="members-toolbar">
      <p className="members-count" role="status">
        {visible.length !== agents.length ? rich('전체 {total} 중 {shown} 표시', { total, shown }) : rich('전체 {total}', { total })}
      </p>
      <div className="members-filters admin-agent-filters">
        <label>{t('검색')} <input type="search" placeholder={t('이름, 설명, 만든 사람')} value={search} onChange={event => setSearch(event.target.value)} /></label>
        <label>{t('부서')} <select value={department} onChange={event => setDepartment(event.target.value)}>
          <option value="">{t('전체 부서')}</option>
          {departments.map(([id, name]) => <option key={id} value={id}>{name}</option>)}
        </select></label>
        <label>{t('필요 등급')} <select value={grade} onChange={event => setGrade(event.target.value)}>
          <option value="">{t('전체 등급')}</option>
          {grades.map(value => <option key={value} value={value}>{tf('{n}등급', { n: value })}</option>)}
        </select></label>
        <label>{t('공유 범위')} <select value={scope} onChange={event => setScope(event.target.value)}>
          <option value="">{t('전체 범위')}</option>
          {Object.entries(scopes).map(([id, name]) => <option key={id} value={id}>{t(name)}</option>)}
        </select></label>
      </div>
    </div>
    {feedback && <p role={feedback.tone === 'error' ? 'alert' : 'status'} className={`notice ${feedback.tone}`}>{feedback.text}</p>}
    <div className="members-table admin-agent-table">
      <table>
        <thead><tr><th>{t('에이전트')}</th><th>{t('만든 사람')}</th><th>{t('부서')}</th><th>{t('공유 범위')}</th><th>{t('상태')}</th><th>{t('필요 등급')}</th></tr></thead>
        <tbody>
          {!visible.length && <tr><td colSpan={6} className="members-empty">{t('표시할 에이전트가 없습니다.')}</td></tr>}
          {visible.map(agent => {
            const id = agent.agent_id;
            return <tr key={id}>
              <th scope="row">{agent.name}{agent.description && <small>{agent.description}</small>}</th>
              <td>{agent.owner_name ?? agent.owner_user_id}</td>
              <td>{deptName(agent)}</td>
              <td>{scopes[agent.scope] && t(scopes[agent.scope])}</td>
              <td><div className="admin-agent-status">
                <span>{agent.status === 'active' ? t('사용 중') : t('비활성')}</span>
                <button type="button" className="quiet" disabled={saving !== null} onClick={() => toggle(agent)}>
                  {agent.status === 'active' ? t('비활성화') : t('활성화')}
                </button>
              </div></td>
              <td>{tf('{n}등급', { n: agent.required_grade })}
                <small>{agent.doc_count ? tf('고정 문서 {n}개 기준', { n: agent.doc_count }) : t('고정 문서 없음')}</small></td>
            </tr>;
          })}
        </tbody>
      </table>
    </div>
  </section>;
}
