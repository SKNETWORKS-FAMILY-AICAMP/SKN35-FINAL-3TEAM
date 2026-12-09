// 워크플로 실행 (POST /api/workflows/run, SSE). 이벤트 모양은 apps/api/src/harness/workflow_runner.py.
// 도구는 서버에서 실행한 사람의 권한으로 검사·승인·감사된다. 화면은 상태만 그린다.
import React, { useRef, useState } from 'react';
import { Check, CircleAlert, Play, Square, X } from 'lucide-react';
import { streamWorkflowRun } from '../../lib/api';
import { Spinner } from '../../ui';

const STATUS = { running: '실행 중', waiting: '승인 대기', done: '완료', denied: '막힘', error: '오류', skipped: '건너뜀' };
const BRANCH = { true: 'True', false: 'False', case_1: '경로 1', case_2: '경로 2', default: '기본', approved: '승인', rejected: '반려', error: '실패 경로' };
export const RESULT = { completed: '실행을 마쳤습니다.', denied: '권한 또는 승인으로 실행이 멈췄습니다.', error: '실행이 실패했습니다.',
  running: '실행 중이거나 끝나지 않은 기록입니다.' };

// 노드별 진행 목록 (실행 패널과 실행 기록이 같이 쓴다)
export function Trace({ steps, answering, onAnswer }) {
  return <ol className="trace" aria-live="polite">
    {steps.filter(step => step.status !== 'skipped').map(step => <li key={step.node_id} className={'trace-' + step.status}>
      <div className="trace-head">
        <span className="trace-icon">{step.status === 'running' ? <Spinner size={14} />
          : step.status === 'done' ? <Check size={14} aria-hidden="true" />
          : step.status === 'waiting' ? <CircleAlert size={14} aria-hidden="true" /> : <X size={14} aria-hidden="true" />}</span>
        <strong>#{step.node_id} {step.label}</strong>
        <span className="trace-status">{STATUS[step.status] ?? step.status}</span>
        {step.branch && <span className="trace-branch">→ {BRANCH[step.branch] ?? step.branch}</span>}
        {step.elapsed_ms != null && <small className="muted">{(step.elapsed_ms / 1000).toFixed(1)}초</small>}
      </div>
      {step.detail && <p className="muted">{step.detail}</p>}
      {step.status === 'waiting' && step.routed && <p className="muted">상급자가 알림함에서 승인하면 이어서 실행됩니다.</p>}
      {onAnswer && step.status === 'waiting' && step.call_id && !step.routed && <div className="btn-row">
        <button type="button" className="btn btn-sm btn-primary" disabled={!!answering} onClick={() => onAnswer(step.call_id, true)}>승인</button>
        <button type="button" className="btn btn-sm" disabled={!!answering} onClick={() => onAnswer(step.call_id, false)}>반려</button>
      </div>}
      {step.output && <details><summary>결과 보기</summary><pre>{step.output}</pre></details>}
    </li>)}
  </ol>;
}

export function RunResult({ result }) {
  return <div className={'run-result ' + result.status} role="status">
    <strong>{RESULT[result.status] ?? result.status}</strong>
    {result.detail && <p className="muted">{result.detail}</p>}
    {result.output && <pre>{result.output}</pre>}
  </div>;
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
  const label = <span className="field-label">{field.label || field.name}{field.required && <i aria-hidden="true"> *</i>}</span>;
  if (field.type === 'paragraph') return <label className="field">{label}<textarea rows={2} maxLength={4000} {...common} /></label>;
  if (field.type === 'select') return <label className="field">{label}<select {...common}>
    <option value="">선택 안 함</option>{(field.options ?? []).map(option => <option key={option} value={option}>{option}</option>)}
  </select></label>;
  const type = { number: 'number', date: 'date' }[field.type] ?? 'text';
  return <label className="field">{label}<input type={type} step={type === 'number' ? 'any' : undefined} maxLength={4000} {...common} /></label>;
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

  function update(next) { setSteps(next); onSteps(next); }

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
      const done = await streamWorkflowRun(user, { graph, input, workflow_id: workflowId ?? undefined,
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
      if (!res.ok) {
        const body = await res.json().catch(() => ({}));
        setError(typeof body.detail === 'string' ? body.detail : '승인 요청이 이미 끝났거나 찾을 수 없습니다.');
      }
    } finally {
      setAnswering('');
    }
  }

  return <section className="card wf-run" aria-label="워크플로 실행">
    <div className="card-header"><div><h2><Play size={15} aria-hidden="true" /> 테스트 실행</h2>
      <p>저장하지 않은 편집 내용 그대로 실행합니다{workflowId ? ' (실행 기록에 남습니다)' : ''}. 도구는 내 권한으로 검사되고 감사 기록에 남습니다.</p></div></div>
    <form className="card-body wf-run-form" onSubmit={run}>
      {!!fields.length && <div className="form-grid">
        {fields.map(field => <FieldInput key={field.name} field={field} value={values[field.name]} disabled={running || disabled}
          onChange={value => setValues(previous => ({ ...previous, [field.name]: value }))} />)}
      </div>}
      <label className="field"><span className="field-label">{fields.length ? '추가 입력 (선택, {{input}})' : '입력 ({{input}})'}</span>
        <textarea rows={2} maxLength={4000} value={input} disabled={running || disabled}
          placeholder="예: 당좌예금 개설할 때 필요한 서류는?" onChange={event => setInput(event.target.value)} /></label>
      <div className="btn-row">
        {running ? <button type="button" className="btn" onClick={() => abort.current?.abort()}><Square size={14} />화면 연결 끊기</button>
          : <button className="btn btn-primary" disabled={disabled}><Play size={14} />실행</button>}
      </div>
      {!!steps.length && <Trace steps={steps} answering={answering} onAnswer={answer} />}
      {error && <p role="alert" className="notice error">{error}</p>}
      {result && <RunResult result={result} />}
    </form>
  </section>;
}
