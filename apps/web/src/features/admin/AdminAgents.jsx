// 에이전트 관리: 전체 에이전트 표 + 부서·등급·범위 필터 + 사용 여부 스위치.
// 필요 등급은 관리자가 정하지 않는다: 고정 문서 등급 중 가장 높은 값 (2026-12-03 문서 중심 권한).
import React, { useEffect, useState } from 'react';
import { Bot, Workflow } from 'lucide-react';
import { GRADES, SCOPE } from '../../lib/format';
import { Badge, DataTable, ErrorState, Loading, PageHeader, SearchInput, Switch } from '../../ui';
import { useConfirm } from '../../ui/feedback';

const scopeTone = { personal: '', dept: 'primary', company: 'violet' };

export function AdminAgents({ request, changeStatus, notify, description }) {
  const confirm = useConfirm();
  const [agents, setAgents] = useState(null);
  const [error, setError] = useState('');
  const [search, setSearch] = useState('');
  const [department, setDepartment] = useState('');
  const [grade, setGrade] = useState('');
  const [scope, setScope] = useState('');
  const [status, setStatus] = useState('');
  const [saving, setSaving] = useState(null);

  useEffect(() => {
    const controller = new AbortController();
    request('', { signal: controller.signal }).then(items => {
      if (!controller.signal.aborted) setAgents(items);
    }).catch(problem => {
      if (!controller.signal.aborted) setError(problem.message);
    });
    return () => controller.abort();
  }, [request]);

  async function toggle(agent, enable) {
    if (!enable && !await confirm({ title: '에이전트 비활성화', body: `'${agent.name}'을(를) 비활성화할까요?\n만든 사람과 공유받은 사람 모두 이 에이전트로 작업할 수 없게 됩니다.`, confirmLabel: '비활성화', danger: true })) return;
    const id = agent.agent_id;
    setSaving(id);
    try {
      const updated = await changeStatus(id, enable);
      setAgents(previous => previous.map(item => item.agent_id === id ? { ...item, status: updated.status } : item));
      notify(`${agent.name}을(를) ${enable ? '활성화' : '비활성화'}했습니다.`, 'ok');
    } catch (problem) {
      notify(problem.message);
    } finally {
      setSaving(null);
    }
  }

  const header = <PageHeader title="에이전트 관리" description={description} />;
  if (error) return <div className="page wide">{header}<ErrorState message={error} /></div>;
  if (!agents) return <div className="page wide">{header}<Loading /></div>;

  const deptKey = agent => String(agent.owner_dept_id ?? 'unassigned');
  const deptName = agent => agent.owner_dept_name ?? (agent.owner_dept_id == null ? '미지정' : `부서 ${agent.owner_dept_id}`);
  const departments = [...new Map(agents.map(agent => [deptKey(agent), deptName(agent)]))]
    .sort((a, b) => a[1].localeCompare(b[1], 'ko', { numeric: true }));
  const keyword = search.trim().toLocaleLowerCase();
  const visible = agents.filter(agent =>
    (!department || deptKey(agent) === department) &&
    (!grade || String(agent.required_grade) === grade) &&
    (!scope || agent.scope === scope) &&
    (!status || agent.status === status) &&
    (!keyword || [agent.name, agent.description, agent.owner_name, agent.owner_user_id].some(value => value?.toLocaleLowerCase().includes(keyword))));
  const filtering = keyword || department || grade || scope || status;

  return <div className="page wide">
    {header}
    <div className="toolbar">
      <SearchInput value={search} onChange={setSearch} label="에이전트 검색" placeholder="이름·설명·만든 사람" />
      <select className="select" aria-label="부서" value={department} onChange={event => setDepartment(event.target.value)}>
        <option value="">전체 부서</option>{departments.map(([id, name]) => <option key={id} value={id}>{name}</option>)}
      </select>
      <select className="select" aria-label="필요 등급" value={grade} onChange={event => setGrade(event.target.value)}>
        <option value="">전체 등급</option>{GRADES.map(value => <option key={value} value={value}>{value}등급</option>)}
      </select>
      <select className="select" aria-label="공유 범위" value={scope} onChange={event => setScope(event.target.value)}>
        <option value="">전체 범위</option>{Object.entries(SCOPE).map(([id, name]) => <option key={id} value={id}>{name}</option>)}
      </select>
      <select className="select" aria-label="상태" value={status} onChange={event => setStatus(event.target.value)}>
        <option value="">전체 상태</option><option value="active">사용 중</option><option value="disabled">비활성</option>
      </select>
      <span className="spacer" />
      <span className="toolbar-count" role="status">전체 <strong>{agents.length}</strong>개{filtering && <> 중 <strong>{visible.length}</strong>개</>}</span>
    </div>
    <DataTable label="전체 에이전트" empty="조건에 맞는 에이전트가 없습니다." columns={[
      { key: 'name', title: '에이전트' }, { key: 'owner', title: '만든 사람', width: 130 }, { key: 'dept', title: '부서', width: 120 },
      { key: 'scope', title: '공유 범위', width: 110 }, { key: 'grade', title: '필요 등급', width: 150 }, { key: 'status', title: '사용', width: 110 }]}
      rows={visible.map(agent => {
        const Icon = agent.is_workflow ? Workflow : Bot;
        const on = agent.status === 'active';
        return <tr key={agent.agent_id} className={on ? '' : 'row-muted'}>
          <th scope="row"><span className="cell-with-icon"><span className="avatar agent sm"><Icon size={14} aria-hidden="true" /></span>
            <span>{agent.name}{agent.description && <span className="cell-sub clamp-1">{agent.description}</span>}</span></span></th>
          <td>{agent.owner_name ?? agent.owner_user_id}<span className="cell-sub">{agent.owner_user_id}</span></td>
          <td>{deptName(agent)}</td>
          <td><Badge tone={scopeTone[agent.scope]}>{SCOPE[agent.scope]}</Badge></td>
          <td>{agent.required_grade}등급<span className="cell-sub">{agent.doc_count ? `고정 문서 ${agent.doc_count}개 기준` : '고정 문서 없음'}</span></td>
          <td><span className="switch-cell"><Switch checked={on} busy={saving === agent.agent_id} disabled={saving !== null}
            label={`${agent.name} ${on ? '비활성화' : '활성화'}`} onChange={value => toggle(agent, value)} /><span>{on ? '사용 중' : '비활성'}</span></span></td>
        </tr>;
      })} />
  </div>;
}
