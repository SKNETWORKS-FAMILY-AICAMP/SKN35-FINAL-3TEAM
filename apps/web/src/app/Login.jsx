// 로그인 (서버가 AUTH_MODE=session 일 때만). 비밀번호 확인과 로그인 상태 기억은 서버가 한다 (/api/auth/login → HttpOnly 쿠키).
// 화면은 비밀번호도 토큰도 저장하지 않는다.
import React, { useState } from 'react';
import { Eye, EyeOff, FileSearch, Lock, LogIn, Moon, ShieldCheck, Sun, Workflow } from 'lucide-react';
import Logo from './Logo';
import { Spinner } from '../ui';

const POINTS = [
  { icon: ShieldCheck, title: '권한 안에서만', text: '부서·직무·보안 등급에 맞는 도구와 문서만 씁니다.' },
  { icon: FileSearch, title: '근거와 함께', text: '사내 규정 원문을 찾아 근거를 달아 답합니다.' },
  { icon: Workflow, title: '과정이 보이게', text: '계획부터 검증까지 진행 단계와 승인 요청을 보여 줍니다.' },
];

export default function Login({ onLogin, message, tone = 'error', theme, setTheme }) {
  const [loginId, setLoginId] = useState('');
  const [password, setPassword] = useState('');
  const [show, setShow] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(tone === 'error' ? message ?? '' : '');
  const [info, setInfo] = useState(tone === 'ok' ? message ?? '' : '');
  const dark = theme === 'dark';

  async function submit(event) {
    event.preventDefault();
    setInfo('');
    if (!loginId.trim() || !password) { setError('사번과 비밀번호를 입력해 주세요.'); return; }
    setBusy(true); setError('');
    let res;
    try {
      res = await fetch('/api/auth/login', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ login_id: loginId.trim(), password }),
      });
    } catch {
      setError('서버에 연결할 수 없습니다. 백엔드(uvicorn)가 켜져 있는지 확인하세요.');
      setBusy(false);
      return;
    }
    const data = await res.json().catch(() => null);
    if (!res.ok) {
      setError(typeof data?.detail === 'string' ? data.detail
        : res.status >= 500 ? '서버 오류로 로그인하지 못했습니다. DB(PostgreSQL)가 켜져 있는지 확인하세요.' : '로그인하지 못했습니다.');
      setBusy(false);
      return;
    }
    setPassword('');
    onLogin(data);
  }

  return <div className="login">
    <button type="button" className="btn btn-icon btn-ghost login-theme" onClick={() => setTheme(dark ? 'light' : 'dark')}
      aria-label={dark ? '라이트 모드로' : '다크 모드로'} title={dark ? '라이트 모드로' : '다크 모드로'}>{dark ? <Sun size={18} /> : <Moon size={18} />}</button>
    <section className="login-intro" aria-label="Agent Argus 소개">
      <div className="login-brand"><Logo size={34} dark={dark} /><span><strong>Agent Argus</strong><small>사내 업무 에이전트</small></span></div>
      <h1>믿고 맡기는<br /><em>사내 AI 에이전트</em></h1>
      <p>말로 설명하면 에이전트가 만들어지고, 회사가 허락한 도구와 문서 안에서만 일합니다.</p>
      <ul className="login-points">{POINTS.map(({ icon: Icon, title, text }) => <li key={title}>
        <span className="option-icon sm"><Icon size={17} aria-hidden="true" /></span><span><strong>{title}</strong><small>{text}</small></span>
      </li>)}</ul>
    </section>
    <main className="login-main">
      <form className="login-card" onSubmit={submit}>
        <span className="badge outline login-chip"><Lock size={12} aria-hidden="true" />사내망 전용</span>
        <h2>로그인</h2>
        <p className="muted">사내 계정(사번)으로 로그인하세요.</p>
        {info && <p className="notice ok" role="status">{info}</p>}
        <label className="field"><span className="field-label">사번</span>
          <input value={loginId} onChange={event => { setLoginId(event.target.value); setError(''); }}
            autoComplete="username" autoFocus spellCheck={false} disabled={busy} placeholder="예: E1001" /></label>
        <label className="field"><span className="field-label">비밀번호</span>
          <span className="password">
            <input type={show ? 'text' : 'password'} value={password} onChange={event => { setPassword(event.target.value); setError(''); }}
              autoComplete="current-password" disabled={busy} />
            <button type="button" className="btn btn-icon btn-ghost btn-sm" onClick={() => setShow(value => !value)}
              aria-label={show ? '비밀번호 숨기기' : '비밀번호 보기'}>{show ? <EyeOff size={16} /> : <Eye size={16} />}</button>
          </span></label>
        {error && <p className="notice error" role="alert">{error}</p>}
        <button className="btn btn-primary btn-lg btn-block" type="submit" disabled={busy}>
          {busy ? <Spinner size={17} /> : <LogIn size={17} />}{busy ? '확인 중' : '로그인'}</button>
        <p className="login-help">비밀번호를 잊었거나 계정이 잠기면(5회 실패 시 10분) 관리자에게 문의하세요. 접속과 작업은 기록됩니다.</p>
      </form>
    </main>
  </div>;
}
