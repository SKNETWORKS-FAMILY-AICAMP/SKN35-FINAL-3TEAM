// 새 화면(v2) 시작점. 서버의 로그인 방식을 먼저 묻는다: dev 면 사용자 선택, session 이면 로그인 화면 → 로그인한 사람으로 App.
import React, { useEffect, useState } from 'react';
import { createRoot } from 'react-dom/client';
import './styles/tokens.css';
import './styles/base.css';
import './styles/ui.css';
import './styles/shell.css';
import './styles/chat.css';
import './styles/pages.css';
import './styles/workflow.css';
import './styles/login.css';
import App from './app/App';
import Login from './app/Login';
import { FeedbackProvider } from './ui/feedback';
import { Spinner } from './ui';
import Logo from './app/Logo';
import { RotateCw } from 'lucide-react';

const THEME_KEY = 'argus-v2.theme';
const BOOT_RETRY_MS = 2000;
const BOOT_ATTEMPTS = 45;  // 약 1분 반 (문서 검색 모델을 처음 불러오는 시간 포함)

// 서버 연결 확인 화면: 첫 1초 남짓은 아무것도 안 그려 깜빡임을 막고, 그 뒤엔 연결 중임을 알린다
function Connecting({ attempt, failed, onRetry }) {
  if (!failed && attempt === 0) return null;
  return <main className="boot" aria-live="polite">
    <Logo size={40} />
    {failed ? <>
      <h1>서버에 연결할 수 없습니다</h1>
      <p>백엔드(uvicorn)가 켜져 있는지 확인한 뒤 다시 시도하세요.</p>
      <button type="button" className="btn btn-primary" onClick={onRetry}><RotateCw size={15} />다시 시도</button>
    </> : <>
      <h1><Spinner size={18} />서버에 연결하는 중입니다</h1>
      <p>서버가 막 켜졌다면 문서 검색 모델을 불러오느라 1분 정도 걸릴 수 있습니다.</p>
    </>}
  </main>;
}

// 저장한 값이 없으면 OS 설정을 따른다 (로그인 화면도 같은 테마)
function readTheme() {
  try { const saved = localStorage.getItem(THEME_KEY); if (saved === 'light' || saved === 'dark') return saved; } catch { /* 없음 */ }
  return matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'light';
}
document.documentElement.dataset.theme = readTheme();

function Root() {
  const [auth, setAuth] = useState({ mode: null, userId: null, message: '' });
  const [theme, setTheme] = useState(readTheme);
  useEffect(() => {
    document.documentElement.dataset.theme = theme;
    document.querySelector('meta[name="theme-color"]')?.setAttribute('content', theme === 'dark' ? '#13161a' : '#f6f7f9');
    try { localStorage.setItem(THEME_KEY, theme); } catch { /* 저장 못 해도 동작 */ }
  }, [theme]);

  // 서버가 막 켜져 모델을 불러오는 중이면 첫 요청이 실패한다. 개발 모드로 넘어가지 않고 연결될 때까지 다시 묻는다
  const [boot, setBoot] = useState({ attempt: 0, failed: false });
  useEffect(() => {
    if (boot.failed) return undefined;
    let cancelled = false;
    let timer;
    (async () => {
      try {
        const res = await fetch('/api/auth/mode');
        if (!res.ok) throw new Error('mode ' + res.status);
        const { mode } = await res.json();
        if (mode !== 'session') { if (!cancelled) setAuth({ mode: 'dev', userId: null, message: '' }); return; }
        const meRes = await fetch('/api/me');  // 쿠키가 살아 있으면 다시 로그인하지 않는다
        if (!meRes.ok && meRes.status !== 401) throw new Error('me ' + meRes.status);
        const me = meRes.ok ? await meRes.json() : null;
        if (!cancelled) setAuth({ mode, userId: me?.user_id ?? null, message: '' });
      } catch {
        if (cancelled) return;
        if (boot.attempt + 1 >= BOOT_ATTEMPTS) setBoot(previous => ({ ...previous, failed: true }));
        else timer = setTimeout(() => setBoot(previous => ({ ...previous, attempt: previous.attempt + 1 })), BOOT_RETRY_MS);
      }
    })();
    return () => { cancelled = true; clearTimeout(timer); };
  }, [boot.attempt, boot.failed]);

  useEffect(() => {
    if (auth.mode !== 'session' || !auth.userId) return undefined;
    const expired = () => setAuth({ mode: 'session', userId: null, message: '로그인이 만료되었습니다. 다시 로그인해 주세요.' });
    addEventListener('auth-expired', expired);
    return () => removeEventListener('auth-expired', expired);
  }, [auth.mode, auth.userId]);

  async function logout() {
    await fetch('/api/auth/logout', { method: 'POST' }).catch(() => null);
    setAuth({ mode: 'session', userId: null, message: '로그아웃했습니다.', tone: 'ok' });
  }

  if (!auth.mode) return <Connecting attempt={boot.attempt} failed={boot.failed}
    onRetry={() => setBoot({ attempt: 0, failed: false })} />;
  return <FeedbackProvider>
    {auth.mode === 'session' && !auth.userId
      ? <Login key={auth.message} message={auth.message} tone={auth.tone} theme={theme} setTheme={setTheme}
        onLogin={user => setAuth({ mode: 'session', userId: user.user_id, message: '' })} />
      : <App key={auth.userId ?? 'dev'} theme={theme} setTheme={setTheme} session={auth.mode === 'session' ? { userId: auth.userId, logout } : null} />}
  </FeedbackProvider>;
}

createRoot(document.getElementById('root')).render(<Root />);
