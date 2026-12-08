// 사용자 로그(기간·부서·구성원 필터, 페이지 넘김)와 예약 작업(평일 정해진 시각, 지금 실행)
import React, { useCallback, useEffect, useState } from 'react';
import { CalendarClock, ChevronLeft, ChevronRight, Play, RefreshCw, RotateCcw, Search } from 'lucide-react';
import { api } from '../../lib/api';
import { dateTime } from '../../lib/format';
import { Badge, DataTable, EmptyState, ErrorState, Loading, PageHeader, Spinner } from '../../ui';
import { useConfirm } from '../../ui/feedback';

const EMPTY_FILTERS = { start: '', end: '', dept_id: '', user_id: '' };
const EVENT_LABELS = {
  login: '로그인', login_failed: '로그인 실패', logout: '로그아웃', chat_run: '채팅 요청',
  tool_call: '도구 호출', doc_register: '사내 문서 등록', work_upload: '작업 파일 업로드',
  work_purge: '작업 파일 정리', output_download: '문서 다운로드', agent_share: '에이전트 공유 요청',
  agent_create: '에이전트 생성', agent_delete: '에이전트 삭제',
};
const RESULT = {
  allow: ['허용', 'ok'], deny: ['차단', 'off'], ask: ['승인 필요', 'warn'], approved: ['승인', 'ok'], rejected: ['반려', 'off'],
  success: ['성공', 'ok'], failure: ['실패', 'off'], timeout: ['시간 초과', 'off'], completed: ['완료', 'ok'],
  max_turns: ['최대 단계 도달', 'warn'], denied: ['차단', 'off'], requested: ['요청함', 'primary'],
};
const SHARE_SCOPE = { dept: '부서 공유', company: '전사 공유' };

export function ActivityLogs({ request, loadMembers, loadDepartments, description }) {
  const [draft, setDraft] = useState(EMPTY_FILTERS);
  const [query, setQuery] = useState({ filters: EMPTY_FILTERS, page: 1 });
  const [options, setOptions] = useState({ members: [], departments: [] });
  const [optionError, setOptionError] = useState('');
  const [result, setResult] = useState(null);
  const [error, setError] = useState('');

  useEffect(() => {
    let current = true;
    Promise.all([loadMembers(), loadDepartments()])
      .then(([members, departments]) => { if (current) setOptions({ members, departments }); })
      .catch(reason => { if (current) setOptionError(reason.message); });
    return () => { current = false; };
  }, [loadMembers, loadDepartments]);

  useEffect(() => {
    let current = true;
    const params = new URLSearchParams({ page: query.page });
    for (const [key, value] of Object.entries(query.filters)) if (value) params.set(key, value);
    setResult(null);
    setError('');
    request(params.toString())
      .then(data => { if (current) setResult(data); })
      .catch(reason => { if (current) setError(reason.message); });
    return () => { current = false; };
  }, [query, request]);

  const edit = event => { const { name, value } = event.target; setDraft(previous => ({ ...previous, [name]: value })); };

  return <div className="page wide">
    <PageHeader title="사용자 로그" description={description} />
    <form className="filter-card card" onSubmit={event => { event.preventDefault(); setQuery({ filters: draft, page: 1 }); }}>
      <label className="field"><span className="field-label">시작일</span><input type="date" name="start" value={draft.start} max={draft.end || undefined} onChange={edit} /></label>
      <label className="field"><span className="field-label">종료일</span><input type="date" name="end" value={draft.end} min={draft.start || undefined} onChange={edit} /></label>
      <label className="field"><span className="field-label">부서</span><select name="dept_id" value={draft.dept_id} onChange={edit}>
        <option value="">전체 부서</option>{options.departments.map(dept => <option key={dept.dept_id} value={dept.dept_id}>{dept.dept_name}</option>)}</select></label>
      <label className="field"><span className="field-label">구성원</span><select name="user_id" value={draft.user_id} onChange={edit}>
        <option value="">전체 구성원</option>{options.members.map(member => <option key={member.user_id} value={member.user_id}>{member.name} ({member.user_id})</option>)}</select></label>
      <div className="filter-actions">
        <button type="button" className="btn" onClick={() => { setDraft(EMPTY_FILTERS); setQuery({ filters: EMPTY_FILTERS, page: 1 }); }}><RotateCcw size={15} />초기화</button>
        <button className="btn btn-primary"><Search size={15} />조회</button>
      </div>
    </form>
    {optionError && <ErrorState message={`부서와 구성원 목록을 불러오지 못했습니다. ${optionError}`} />}
    {error ? <ErrorState message={error} onRetry={() => setQuery(previous => ({ ...previous }))} /> : !result ? <Loading rows={6} /> : <>
      <DataTable label="사용자 로그" empty="조회 조건에 맞는 로그가 없습니다." columns={[
        { key: 'time', title: '시간 (KST)', width: 190 }, { key: 'who', title: '구성원', width: 170 }, { key: 'dept', title: '부서', width: 120 },
        { key: 'event', title: '활동', width: 150 }, { key: 'target', title: '대상' }, { key: 'result', title: '결과', width: 120 }]}
        rows={result.items.map(item => {
          const [label, tone] = RESULT[item.result] ?? [item.result ?? '—', ''];
          return <tr key={item.log_id}>
            <td className="muted nowrap">{dateTime(item.occurred_at, { seconds: true })}</td>
            <th scope="row">{item.user_name ?? item.user_id ?? '알 수 없음'}{item.user_name && item.user_id && <span className="cell-sub">{item.user_id}</span>}</th>
            <td>{item.department ?? '—'}</td>
            <td>{EVENT_LABELS[item.event] ?? item.event}</td>
            <td className="clamp-cell">{item.target ?? '—'}{SHARE_SCOPE[item.scope] && ` · ${SHARE_SCOPE[item.scope]}`}</td>
            <td>{item.result ? <Badge tone={tone}>{label}</Badge> : '—'}</td>
          </tr>;
        })} />
      <div className="pager">
        <button type="button" className="btn btn-sm" disabled={query.page === 1} onClick={() => setQuery(previous => ({ ...previous, page: previous.page - 1 }))}><ChevronLeft size={15} />이전</button>
        <span>{query.page}페이지</span>
        <button type="button" className="btn btn-sm" disabled={!result.has_next} onClick={() => setQuery(previous => ({ ...previous, page: previous.page + 1 }))}>다음<ChevronRight size={15} /></button>
      </div>
    </>}
  </div>;
}

const RUN_STATUS = { ok: ['완료', 'ok'], error: ['실패', 'off'] };
const TRIGGER_LABEL = { schedule: '예약', manual: '지금 실행', catch_up: '늦게 켜져 보충 실행' };

export function SchedulesPage({ user, notify, description }) {
  const confirm = useConfirm();
  const [data, setData] = useState(null);
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(null);

  const load = useCallback(async () => {
    try { setData(await api(user, '/api/admin/schedules')); setError(''); } catch (problem) { setError(problem.message); }
  }, [user]);
  useEffect(() => { load(); }, [load]);

  async function run(job) {
    if (!await confirm({ title: '지금 실행', body: `'${job.name}' 작업을 지금 실행할까요?\n예약 시각을 기다리지 않고 바로 돕니다.`, confirmLabel: '실행' })) return;
    setBusy(job.id);
    try { await api(user, `/api/admin/schedules/${job.id}/run`, { method: 'POST' }); notify(`'${job.name}'을(를) 실행했습니다.`, 'ok'); }
    catch (problem) { notify(problem.message); }
    finally { setBusy(null); load(); }
  }

  return <div className="page">
    <PageHeader title="예약 작업" description={description}
      actions={<button type="button" className="btn" onClick={load}><RefreshCw size={15} />새로고침</button>} />
    {error ? <ErrorState message={error} onRetry={load} /> : !data ? <Loading /> : <>
      <p className={'notice ' + (data.running ? 'ok' : 'lock')}><CalendarClock size={15} aria-hidden="true" />
        <span>{data.running ? '예약 실행이 켜져 있습니다. 평일 정해진 시각에 자동으로 돕니다. 서버가 그 시각 뒤에 켜지면 시장 데이터 수집은 켜질 때 한 번 돕니다.' : '예약 실행이 꺼져 있습니다 (SCHEDULER_ENABLED=true 로 켭니다). 지금 실행은 언제든 할 수 있습니다.'}</span></p>
      {data.jobs.length ? <ul className="job-list">{data.jobs.map(job => {
        const [label, tone] = RUN_STATUS[job.last_run?.status] ?? [job.last_run?.status, ''];
        return <li key={job.id} className="job card">
          <div className="job-time"><strong>{job.at}</strong><small>평일</small></div>
          <div className="job-body">
            <h3>{job.name}</h3>
            <p className="muted">다음 실행 {job.next_run ? dateTime(job.next_run) : '—'}</p>
            {job.last_run ? <details className="job-last"><summary><Badge tone={tone}>{label}</Badge>
              <span className="muted">마지막 {dateTime(job.last_run.started_at)} · {TRIGGER_LABEL[job.last_run.trigger] ?? '지금 실행'}</span></summary>
              <pre>{JSON.stringify(job.last_run.result, null, 1)}</pre></details> : <p className="muted">아직 실행 안 함</p>}
          </div>
          <button type="button" className="btn btn-sm" disabled={busy !== null} onClick={() => run(job)}>
            {busy === job.id ? <Spinner size={14} /> : <Play size={14} />}지금 실행</button>
        </li>;
      })}</ul> : <div className="card"><EmptyState title="예약 작업이 없습니다" /></div>}
    </>}
  </div>;
}
