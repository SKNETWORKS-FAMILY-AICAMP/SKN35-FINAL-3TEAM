// 실행 기록 (GET /api/workflows/{id}/runs, 내가 실행한 것만) · 게시 기록 (GET /api/workflows/{id}/releases)
import React, { useEffect, useState } from 'react';
import { ChevronDown, History, RotateCcw, Tag } from 'lucide-react';
import { Badge, EmptyState, Loading, Tabs } from '../../ui';
import { RunResult, Trace } from './WorkflowRun';

const TRIGGER = { test: '테스트', chat: '채팅', schedule: '일정' };
const STATUS = { completed: ['완료', 'ok'], denied: ['막힘', 'warn'], error: ['실패', 'off'], running: ['진행 중', 'primary'] };
const PAGE = 50;
const when = value => new Date(value).toLocaleString('ko-KR', { month: 'numeric', day: 'numeric', hour: '2-digit', minute: '2-digit' });
const seconds = run => run.finished_at ? ((new Date(run.finished_at) - new Date(run.started_at)) / 1000).toFixed(1) + '초' : '';

export function WorkflowHistory({ workflowId, request, reload, published, onShowSteps, onRestore, disabled }) {
  const [tab, setTab] = useState('runs');
  const [runs, setRuns] = useState(null);
  const [releases, setReleases] = useState(null);
  const [offset, setOffset] = useState(0);
  const [open, setOpen] = useState(null);
  const [error, setError] = useState('');

  useEffect(() => {
    let current = true;
    setError('');
    const path = '/' + encodeURIComponent(workflowId);
    const load = tab === 'runs' ? request(`${path}/runs?offset=${offset}`) : request(`${path}/releases`);
    (tab === 'runs' ? setRuns : setReleases)(null);
    load.then(rows => { if (current) (tab === 'runs' ? setRuns : setReleases)(rows); })
      .catch(problem => { if (current) setError(problem.message); });
    return () => { current = false; };
  }, [workflowId, request, tab, offset, reload]);

  async function show(run) {
    if (open?.id === run.id) { setOpen(null); onShowSteps([]); return; }
    try {
      const detail = await request(`/${encodeURIComponent(workflowId)}/runs/${encodeURIComponent(run.id)}`);
      setOpen(detail);
      onShowSteps(detail.steps);
    } catch (problem) {
      setError(problem.message);
    }
  }

  return <section className="card wf-history" aria-label="워크플로 기록">
    <div className="card-tabs"><Tabs label="기록 종류" value={tab} onChange={setTab} items={[
      { key: 'runs', label: '실행 기록', icon: History }, { key: 'releases', label: '게시 기록', icon: Tag }]} /></div>
    <div className="card-body flush">
      {error && <p role="alert" className="notice error">{error}</p>}
      {tab === 'runs' && <>
        {runs === null && !error && <div className="card-pad"><Loading /></div>}
        {runs?.length === 0 && <EmptyState compact icon={History} title="아직 실행 기록이 없습니다" description="테스트 실행이나 채팅에서 실행하면 여기에 남습니다." />}
        {!!runs?.length && <ul className="history-list">{runs.slice(0, PAGE).map(run => {
          const [label, tone] = STATUS[run.status] ?? [run.status, ''];
          return <li key={run.id} className={open?.id === run.id ? 'open' : ''}>
            <button type="button" className="history-row" aria-expanded={open?.id === run.id} onClick={() => show(run)}>
              <Badge tone={tone}>{label}</Badge>
              <span>{TRIGGER[run.trigger] ?? run.trigger}</span>
              <span className="muted">{run.release_no ? `게시 v${run.release_no}` : '초안'}</span>
              <span className="history-input">{run.input || ''}</span>
              <small className="muted">{when(run.started_at)} {seconds(run)}</small>
              <ChevronDown size={15} className="chev" aria-hidden="true" />
            </button>
            {open?.id === run.id && <div className="history-detail">
              {open.inputs && <dl className="dl">{Object.entries(open.inputs).map(([key, value]) =>
                <React.Fragment key={key}><dt>{key}</dt><dd>{value || '—'}</dd></React.Fragment>)}</dl>}
              <Trace steps={open.steps} />
              <RunResult result={open} />
            </div>}
          </li>;
        })}</ul>}
        {runs && (offset > 0 || runs.length > PAGE) && <div className="pager">
          <button type="button" className="btn btn-sm" disabled={!offset} onClick={() => setOffset(value => value - PAGE)}>이전</button>
          <button type="button" className="btn btn-sm" disabled={runs.length <= PAGE} onClick={() => setOffset(value => value + PAGE)}>다음</button>
        </div>}
      </>}
      {tab === 'releases' && <>
        {releases === null && !error && <div className="card-pad"><Loading /></div>}
        {releases?.length === 0 && <EmptyState compact icon={Tag} title="아직 게시하지 않았습니다" description="게시해야 채팅에서 이 워크플로를 쓸 수 있습니다." />}
        {!!releases?.length && <ul className="history-list">{releases.map(release => <li key={release.release_no}>
          <div className="history-row">
            <strong>v{release.release_no}</strong>
            {release.release_no === published && <Badge tone="ok">채팅에서 사용 중</Badge>}
            <span className="history-input">{release.note || release.name}</span>
            <small className="muted">{when(release.published_at)}</small>
            <button type="button" className="btn btn-sm" disabled={disabled} onClick={() => onRestore(release.release_no)}
              title="이 버전을 편집 중인 초안으로 불러옵니다. 채팅에 반영하려면 다시 게시하세요."><RotateCcw size={14} />초안으로 불러오기</button>
          </div>
        </li>)}</ul>}
      </>}
    </div>
  </section>;
}
