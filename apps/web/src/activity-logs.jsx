import React, { useEffect, useState } from 'react';
import { t, tc, tf } from './i18n';

const EMPTY_FILTERS = { start: '', end: '', dept_id: '', user_id: '' };
const EVENT_LABELS = {
  login: '로그인', login_failed: '로그인 실패', logout: '로그아웃', chat_run: '채팅 요청',
  tool_call: '도구 호출', doc_register: '사내 문서 등록', work_upload: '작업 파일 업로드',
  work_purge: '작업 파일 정리', output_download: '문서 다운로드', agent_share: '에이전트 공유 요청',
  agent_create: '에이전트 생성', agent_delete: '에이전트 삭제',
};
const RESULT_LABELS = {
  allow: '허용', deny: '차단', ask: '승인 필요', approved: '승인', rejected: '반려',
  success: '성공', failure: '실패', timeout: '시간 초과', completed: '완료',
  max_turns: '최대 단계 도달', denied: '차단', requested: '요청함',
};
const SHARE_SCOPE = { dept: '부서 공유', company: '전사 공유' };
const dateTime = new Intl.DateTimeFormat('ko-KR', {
  timeZone: 'Asia/Seoul', dateStyle: 'short', timeStyle: 'medium', hourCycle: 'h23',
});

export function ActivityLogs({ request, loadMembers, loadDepartments }) {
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
    for (const [key, value] of Object.entries(query.filters)) {
      if (value) params.set(key, value);
    }
    setResult(null);
    setError('');
    request(params.toString())
      .then(data => { if (current) setResult(data); })
      .catch(reason => { if (current) setError(reason.message); });
    return () => { current = false; };
  }, [query, request]);

  function edit(event) {
    const { name, value } = event.target;
    setDraft(previous => ({ ...previous, [name]: value }));
  }

  return <section className="panel members-directory" aria-label={t('사용자 활동 로그')}>
    <form className="members-toolbar members-filters activity-filters" onSubmit={event => {
      event.preventDefault();
      setQuery({ filters: draft, page: 1 });
    }}>
      <label>{t('시작일')} <input type="date" name="start" value={draft.start} max={draft.end || undefined} onChange={edit} /></label>
      <label>{t('종료일')} <input type="date" name="end" value={draft.end} min={draft.start || undefined} onChange={edit} /></label>
      <label>{t('부서')} <select name="dept_id" value={draft.dept_id} onChange={edit}>
        <option value="">{t('전체 부서')}</option>
        {options.departments.map(dept => <option key={dept.dept_id} value={dept.dept_id}>{dept.dept_name}</option>)}
      </select></label>
      <label>{t('구성원')} <select name="user_id" value={draft.user_id} onChange={edit}>
        <option value="">{t('전체 구성원')}</option>
        {options.members.map(member => <option key={member.user_id} value={member.user_id}>{member.name} ({member.user_id})</option>)}
      </select></label>
      <div className="activity-pagination">
        <button className="primary">{tc('조회', 'button')}</button>
        <button className="quiet" type="button" onClick={() => {
          setDraft(EMPTY_FILTERS); setQuery({ filters: EMPTY_FILTERS, page: 1 });
        }}>{t('초기화')}</button>
      </div>
    </form>
    {optionError && <p role="alert" className="notice error">{t('부서와 구성원 목록을 불러오지 못했습니다.')} {optionError}</p>}
    {error && <p role="alert" className="notice error">{error}</p>}
    {!result && !error && <p className="members-toolbar muted" role="status">{t('로그를 불러오는 중입니다.')}</p>}
    {result && <>
      <div className="members-table activity-table">
        <table aria-label={t('사용자 로그')}>
          <thead><tr><th scope="col">{t('시간 (KST)')}</th><th scope="col">{t('구성원')}</th><th scope="col">{t('부서')}</th><th scope="col">{t('활동')}</th><th scope="col">{t('대상')}</th><th scope="col">{t('결과')}</th></tr></thead>
          <tbody>{result.items.map(item => <tr key={item.log_id}>
            <td>{dateTime.format(new Date(item.occurred_at))}</td>
            <th scope="row">{[item.user_name, item.user_id].filter(Boolean).join(' · ') || t('알 수 없음')}</th>
            <td>{item.department ?? '—'}</td>
            <td>{EVENT_LABELS[item.event] ? tc(EVENT_LABELS[item.event], 'log') : item.event}</td>
            <td>{item.target ?? '—'}{SHARE_SCOPE[item.scope] && ` · ${t(SHARE_SCOPE[item.scope])}`}</td>
            <td>{RESULT_LABELS[item.result] ? tc(RESULT_LABELS[item.result], 'log') : item.result ?? '—'}</td>
          </tr>)}
          {!result.items.length && <tr><td colSpan={6} className="members-empty">{t('조회 조건에 맞는 로그가 없습니다.')}</td></tr>}
          </tbody>
        </table>
      </div>
      <div className="members-toolbar">
        <span className="muted">{tf('{n}페이지', { n: query.page })}</span>
        <div className="activity-pagination">
          <button className="quiet" disabled={query.page === 1} onClick={() => setQuery(previous => ({ ...previous, page: previous.page - 1 }))}>{t('이전')}</button>
          <button className="quiet" disabled={!result.has_next} onClick={() => setQuery(previous => ({ ...previous, page: previous.page + 1 }))}>{t('다음')}</button>
        </div>
      </div>
    </>}
  </section>;
}
