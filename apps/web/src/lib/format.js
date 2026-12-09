// 화면 공통 문구·형식

export const SCOPE = { personal: '개인', dept: '부서 공유', company: '전사 공유' };
export const AGENT_STATUS = { active: '사용 중', disabled: '비활성' };
export const REQUEST_STATUS = { pending: '대기', approved: '승인', rejected: '반려' };
export const ROLE = { admin: '관리자', dept_head: '부서장', member: '팀원' };
export const EFFECT = { read: '조회', write: '등록·변경', send: '발송' };
export const DOC_SCOPE = { company: '전사', dept: '부서', job: '직무' };
export const GRADES = [1, 2, 3, 4, 5];
export const DEFAULT_AGENT = { agent_id: null, name: '기본 에이전트', description: '모든 도구를 쓰는 기본 에이전트' };

export const roleText = roles => (roles ?? []).map(role => ROLE[role] ?? role).join(', ');
export const number = new Intl.NumberFormat('ko-KR').format;

const kst = new Intl.DateTimeFormat('ko-KR', {
  timeZone: 'Asia/Seoul', year: 'numeric', month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', hourCycle: 'h23',
});
const kstSeconds = new Intl.DateTimeFormat('ko-KR', {
  timeZone: 'Asia/Seoul', dateStyle: 'short', timeStyle: 'medium', hourCycle: 'h23',
});

export function dateTime(value, { seconds = false } = {}) {
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return '—';
  return (seconds ? kstSeconds : kst).format(date);
}

export function dateOnly(value) {
  const d = new Date(value);
  return Number.isNaN(d.getTime()) ? '—'
    : `${d.getFullYear()}.${String(d.getMonth() + 1).padStart(2, '0')}.${String(d.getDate()).padStart(2, '0')}`;
}

// "3분 전" 같은 짧은 시각 (최근 대화 목록)
export function relative(ms) {
  if (!ms || ms < 0) return '';
  const diff = Date.now() - ms;
  if (diff < 60_000) return '방금';
  if (diff < 3_600_000) return `${Math.floor(diff / 60_000)}분 전`;
  if (diff < 86_400_000) return `${Math.floor(diff / 3_600_000)}시간 전`;
  if (diff < 7 * 86_400_000) return `${Math.floor(diff / 86_400_000)}일 전`;
  return dateOnly(ms);
}

export function formatSeconds(seconds) {
  if (seconds < 60) return `${seconds < 10 ? seconds.toFixed(1) : Math.round(seconds)}초`;
  return `${Math.floor(seconds / 60)}분 ${Math.round(seconds % 60)}초`;
}

export function parseJson(text) {
  try { return JSON.parse(text); } catch { return null; }
}

// 수정할 수 없는 이유 (에이전트 상세)
export function lockReason(agent, user) {
  // 공유하면 관리 권한이 넘어간다: 부서 공유=부서장, 전사 공유=관리자 (12/09 기획 QA)
  if (agent.pending_share_scope) return '공유 승인 대기 중이라 수정할 수 없습니다.';
  if (agent.scope === 'dept') return '부서 공유된 에이전트는 부서장이 관리합니다. 고쳐 쓰려면 내 에이전트로 복사하세요.';
  if (agent.scope === 'company') return '전사 공유된 에이전트는 관리자가 관리합니다. 고쳐 쓰려면 내 에이전트로 복사하세요.';
  if (agent.owner_user_id !== user) return '다른 사람의 에이전트라 수정할 수 없습니다.';
  return '수정 권한이 없습니다.';
}
