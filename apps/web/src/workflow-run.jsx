import React, { useRef, useState } from 'react';
import { Check, CircleAlert, LoaderCircle, Play, Square, X } from 'lucide-react';
import { t, tf } from './i18n';

// 워크플로 실행 (POST /api/workflows/run, SSE). 이벤트 모양은 apps/api/src/harness/workflow_runner.py 참고.
// 도구는 서버에서 실행한 사람의 권한으로 검사·승인·감사된다. 화면은 상태만 그린다.
async function streamRun(user, body, { signal, onEvent }) {
  const res = await fetch('/api/workflows/run', {
    method: 'POST', signal, headers: { 'X-User-Id': user, 'Content-Type': 'application/json' }, body: JSON.stringify(body),
  });
  if (!res.ok) {
    const data = await res.json().catch(() => null);
    if (res.status === 401) dispatchEvent(new Event('auth-expired'));
    const detail = data?.detail;
    throw new Error(typeof detail === 'string' ? detail : Array.isArray(detail) ? detail.map(d => d.msg).join(', ') : res.statusText);
  }
  const reader = res.body.pipeThrough(new TextDecoderStream()).getReader();
  let buffer = '';
  for (;;) {
    const { value, done } = await reader.read();
    if (done) break;
    buffer += value;
    let end;
    while ((end = buffer.indexOf('\n\n')) >= 0) {
      const chunk = buffer.slice(0, end);
      buffer = buffer.slice(end + 2);
      for (const line of chunk.split('\n')) {
        if (!line.startsWith('data: ')) continue;  // ': keepalive'
        const event = JSON.parse(line.slice(6));
        if (event.type === 'result') return event;
        if (event.type === 'error') throw new Error(event.message);
        onEvent(event);
      }
    }
  }
  throw new Error(t('실행 상황 연결이 끊겼습니다. 서버에서는 실행이 계속될 수 있습니다.'));
}

const STATUS = {
  running: '실행 중', waiting: '승인 대기', done: '완료', denied: '막힘', error: '오류', skipped: '건너뜀',
};
const BRANCH = { true: 'True', false: 'False', case_1: '경로 1', case_2: '경로 2', default: '기본', approved: '승인', rejected: '반려',
  error: '실패 경로' };
export const RESULT = { completed: '실행을 마쳤습니다.', denied: '권한 또는 승인으로 실행이 멈췄습니다.', error: '실행이 실패했습니다.',
  running: '실행 중이거나 끝나지 않은 기록입니다.' };

// 노드별 진행 목록. 실행 패널과 실행 기록 화면이 같이 쓴다
export function Trace({ steps, answering, onAnswer }) {
  return <ol className="workflow-trace" aria-live="polite">
    {steps.filter(step => step.status !== 'skipped').map(step => <li key={step.node_id} className={'trace-' + step.status}>
      <div className="trace-head">
        {step.status === 'running' ? <LoaderCircle size={15} className="spin" aria-hidden="true" />
          : step.status === 'done' ? <Check size={15} aria-hidden="true" />
          : step.status === 'waiting' ? <CircleAlert size={15} aria-hidden="true" />
          : <X size={15} aria-hidden="true" />}
        <strong>#{step.node_id} {step.label}</strong>
        <span className="trace-status">{t(STATUS[step.status] ?? step.status)}</span>
        {step.branch && <span className="trace-branch">→ {t(BRANCH[step.branch] ?? step.branch)}</span>}
        {step.elapsed_ms != null && <small className="muted">{tf('{n}초', { n: (step.elapsed_ms / 1000).toFixed(1) })}</small>}
      </div>
      {step.detail && <p className="muted">{step.detail}</p>}
      {onAnswer && step.status === 'waiting' && step.call_id && <div className="actions">
        <button type="button" className="primary" disabled={!!answering} onClick={() => onAnswer(step.call_id, true)}>{t('승인')}</button>
        <button type="button" className="quiet" disabled={!!answering} onClick={() => onAnswer(step.call_id, false)}>{t('반려')}</button>
      </div>}
      {step.output && <details><summary>{t('결과 보기')}</summary><pre>{step.output}</pre></details>}
    </li>)}
  </ol>;
}

// 노드별 마지막 상태 (캔버스 색칠용)
export function nodeStatuses(steps) {
  const out = {};
  for (const step of steps) out[step.node_id] = step.status;
  return out;
}

function mergeStep(steps, event) {
  const index = steps.findIndex(step => step.node_id === event.node_id);
  if (index < 0) return [...steps, event];
  const next = [...steps];
  next[index] = { ...next[index], ...event, output: event.output ?? next[index].output };
  return next;
}

function FieldInput({ field, value, onChange, disabled }) {
  const common = { value: value ?? '', disabled, required: !!field.required, onChange: event => onChange(event.target.value) };
  const label = (field.label || field.name) + (field.required ? ' *' : '');
  if (field.type === 'paragraph') return <label>{label}<textarea rows={2} maxLength={4000} {...common} /></label>;
  if (field.type === 'select') return <label>{label}<select {...common}>
    <option value="">{t('선택 안 함')}</option>
    {(field.options ?? []).map(option => <option key={option} value={option}>{option}</option>)}
  </select></label>;
  const type = { number: 'number', date: 'date' }[field.type] ?? 'text';
  return <label>{label}<input type={type} step={type === 'number' ? 'any' : undefined} maxLength={4000} {...common} /></label>;
}

export function WorkflowRunPanel({ user, graph, workflowId, onSteps, onFinished, disabled }) {
  const fields = graph.nodes.find(node => node.data.kind === 'start')?.data.inputs ?? [];
  const [values, setValues] = useState({});
  const [input, setInput] = useState('');
  const [steps, setSteps] = useState([]);
  const [result, setResult] = useState(null);
  const [error, setError] = useState('');
  const [running, setRunning] = useState(false);
  const [answering, setAnswering] = useState('');
  const abort = useRef(null);

  function update(next) {
    setSteps(next);
    onSteps(next);
  }

  async function run(event) {
    event.preventDefault();
    if (running) return;
    const controller = new AbortController();
    abort.current = controller;
    let current = [];
    update(current);
    setResult(null);
    setError('');
    setRunning(true);
    try {
      const done = await streamRun(user, { graph, input, workflow_id: workflowId ?? undefined,
        inputs: Object.fromEntries(fields.map(field => [field.name, values[field.name] ?? ''])) }, {
        signal: controller.signal,
        onEvent: step => { if (step.type === 'step') { current = mergeStep(current, step); update(current); } },
      });
      setResult(done);
    } catch (problem) {
      if (problem.name !== 'AbortError') setError(problem.message);
    } finally {
      setRunning(false);
      abort.current = null;
      onFinished?.();
    }
  }

  async function answer(callId, approved) {
    setAnswering(callId);
    try {
      const res = await fetch('/api/approvals/' + encodeURIComponent(callId), {
        method: 'POST', headers: { 'X-User-Id': user, 'Content-Type': 'application/json' }, body: JSON.stringify({ approved }),
      });
      if (!res.ok) setError(t('승인 요청이 이미 끝났거나 찾을 수 없습니다.'));
    } finally {
      setAnswering('');
    }
  }

  return <section className="panel workflow-run" aria-label={t('워크플로 실행')}>
    <form className="workflow-run-bar" onSubmit={run}>
      {!!fields.length && <div className="workflow-run-fields">
        {fields.map(field => <FieldInput key={field.name} field={field} value={values[field.name]}
          disabled={running || disabled} onChange={value => setValues(previous => ({ ...previous, [field.name]: value }))} />)}
      </div>}
      <label>{t(fields.length ? '추가 입력 (선택, {{input}})' : '입력 ({{input}})')}
        <textarea rows={2} maxLength={4000} value={input} disabled={running || disabled}
          placeholder={t('예: 당좌예금 개설할 때 필요한 서류는?')} onChange={event => setInput(event.target.value)} />
      </label>
      {running
        ? <button type="button" className="quiet" onClick={() => abort.current?.abort()}><Square size={15} />{t('화면 연결 끊기')}</button>
        : <button className="primary" disabled={disabled}><Play size={15} />{t('실행')}</button>}
    </form>
    <p className="muted workflow-run-note">{t(workflowId ? '저장하지 않은 편집 내용 그대로 실행합니다 (실행 기록에 남습니다). 도구는 내 권한으로 검사되고 감사 기록에 남습니다.'
      : '저장하지 않은 편집 내용 그대로 실행합니다. 도구는 내 권한으로 검사되고 감사 기록에 남습니다.')}</p>
    {!!steps.length && <Trace steps={steps} answering={answering} onAnswer={answer} />}
    {error && <p role="alert" className="notice error">{error}</p>}
    {result && <div className={'workflow-result ' + result.status} role="status">
      <strong>{t(RESULT[result.status] ?? result.status)}</strong>
      {result.detail && <p className="muted">{result.detail}</p>}
      {result.output && <pre>{result.output}</pre>}
    </div>}
  </section>;
}
