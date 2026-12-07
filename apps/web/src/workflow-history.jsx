import React, { useEffect, useState } from 'react';
import { History, RotateCcw, Tag } from 'lucide-react';
import { RESULT, Trace } from './workflow-run';
import { getLang, t, tf } from './i18n';

// 실행 기록 (GET /api/workflows/{id}/runs, 내가 실행한 것만) · 게시 기록 (GET /api/workflows/{id}/releases)
const TRIGGER = { test: '테스트', chat: '채팅', schedule: '일정' };
const STATUS = { completed: '완료', denied: '막힘', error: '실패', running: '진행 중' };
const PAGE = 50;

const when = value => new Date(value).toLocaleString(getLang() === 'en' ? 'en-US' : 'ko-KR', { month: 'numeric', day: 'numeric', hour: '2-digit', minute: '2-digit' });
const seconds = run => run.finished_at ? tf('{n}초', { n: ((new Date(run.finished_at) - new Date(run.started_at)) / 1000).toFixed(1) }) : '';

export function WorkflowHistory({ workflowId, request, reload, published, onShowSteps, onRestore, disabled }) {
  const [tab, setTab] = useState('runs');
  const [runs, setRuns] = useState(null);
  const [releases, setReleases] = useState(null);
  const [offset, setOffset] = useState(0);
  const [open, setOpen] = useState(null);  // 펼친 실행 기록 (상세)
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
    if (open?.id === run.id) {
      setOpen(null);
      onShowSteps([]);
      return;
    }
    try {
      const detail = await request(`/${encodeURIComponent(workflowId)}/runs/${encodeURIComponent(run.id)}`);
      setOpen(detail);
      onShowSteps(detail.steps);  // 캔버스에 그 실행의 노드 상태를 칠한다
    } catch (problem) {
      setError(problem.message);
    }
  }

  return <section className="panel workflow-history" aria-label={t('워크플로 기록')}>
    <div className="workflow-history-tabs" role="tablist">
      <button type="button" role="tab" aria-selected={tab === 'runs'} className={tab === 'runs' ? 'active' : ''}
        onClick={() => setTab('runs')}><History size={15} />{t('실행 기록')}</button>
      <button type="button" role="tab" aria-selected={tab === 'releases'} className={tab === 'releases' ? 'active' : ''}
        onClick={() => setTab('releases')}><Tag size={15} />{t('게시 기록')}</button>
    </div>
    {error && <p role="alert" className="notice error">{error}</p>}

    {tab === 'runs' && <>
      {runs === null && !error && <p className="muted">{t('불러오는 중입니다.')}</p>}
      {runs?.length === 0 && <p className="muted">{t('아직 실행 기록이 없습니다. 위 실행 패널이나 채팅에서 실행하면 여기에 남습니다.')}</p>}
      {!!runs?.length && <ul className="workflow-history-list">{runs.slice(0, PAGE).map(run => <li key={run.id}
        className={open?.id === run.id ? 'open' : ''}>
        <button type="button" className="workflow-history-row" aria-expanded={open?.id === run.id} onClick={() => show(run)}>
          <span className={'badge run-' + run.status}>{t(STATUS[run.status] ?? run.status)}</span>
          <span>{t(TRIGGER[run.trigger] ?? run.trigger)}</span>
          <span className="muted">{run.release_no ? tf('게시 v{n}', { n: run.release_no }) : t('초안')}</span>
          <span className="workflow-history-input">{run.input || ''}</span>
          <small className="muted">{when(run.started_at)} {seconds(run)}</small>
        </button>
        {open?.id === run.id && <div className="workflow-history-detail">
          {open.inputs && <dl className="workflow-resources">{Object.entries(open.inputs).map(([key, value]) =>
            <React.Fragment key={key}><dt>{key}</dt><dd>{value || '—'}</dd></React.Fragment>)}</dl>}
          <Trace steps={open.steps} />
          <div className={'workflow-result ' + open.status}>
            <strong>{t(RESULT[open.status] ?? open.status)}</strong>
            {open.detail && <p className="muted">{open.detail}</p>}
            {open.output && <pre>{open.output}</pre>}
          </div>
        </div>}
      </li>)}</ul>}
      {runs && (offset > 0 || runs.length > PAGE) && <div className="actions">
        <button type="button" className="quiet" disabled={!offset} onClick={() => setOffset(value => value - PAGE)}>{t('이전')}</button>
        <button type="button" className="quiet" disabled={runs.length <= PAGE} onClick={() => setOffset(value => value + PAGE)}>{t('다음')}</button>
      </div>}
    </>}

    {tab === 'releases' && <>
      {releases === null && !error && <p className="muted">{t('불러오는 중입니다.')}</p>}
      {releases?.length === 0 && <p className="muted">{t('아직 게시하지 않았습니다. 게시해야 채팅에서 이 워크플로를 쓸 수 있습니다.')}</p>}
      {!!releases?.length && <ul className="workflow-history-list">{releases.map(release => <li key={release.release_no}>
        <div className="workflow-history-row">
          <strong>v{release.release_no}</strong>
          {release.release_no === published && <span className="badge">{t('채팅에서 사용 중')}</span>}
          <span className="workflow-history-input">{release.note || release.name}</span>
          <small className="muted">{when(release.published_at)}</small>
          <button type="button" className="quiet" disabled={disabled} onClick={() => onRestore(release.release_no)}
            title={t('이 버전을 편집 중인 초안으로 불러옵니다. 채팅에 반영하려면 다시 게시하세요.')}>
            <RotateCcw size={14} />{t('초안으로 불러오기')}</button>
        </div>
      </li>)}</ul>}
    </>}
  </section>;
}
