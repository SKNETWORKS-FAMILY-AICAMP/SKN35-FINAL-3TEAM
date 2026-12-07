// 화면 언어: 한국어(기본) / English. 플랫폼 이름표(메뉴·제목·버튼)만 바꾼다.
// 채팅 입력·답변·에이전트 프롬프트·문서 내용·서버가 보내는 문구는 바꾸지 않는다 (한국어 그대로).
// 쓰는 법: t('작업 채팅') → 영어 모드면 EN 사전의 값, 없으면 한국어 그대로.
// 고른 언어는 브라우저에 저장한다 (테마와 같은 방식). 바꾸면 useLang() 을 쓰는 Root 가 다시 그려져 화면 전체에 반영된다.
import { useSyncExternalStore } from 'react';
import mainWords from './i18n-main';
import workflowWords from './i18n-workflow';
import adminWords from './i18n-admin';
import miscWords from './i18n-misc';

const LANG_KEY = 'agent-workspace.lang.v1';

function readLang() {
  try { return localStorage.getItem(LANG_KEY) === 'en' ? 'en' : 'ko'; } catch { return 'ko'; }
}

let lang = readLang();
const listeners = new Set();
if (typeof document !== 'undefined') document.documentElement.lang = lang;

export function getLang() { return lang; }

export function setLang(next) {
  lang = next === 'en' ? 'en' : 'ko';
  try { localStorage.setItem(LANG_KEY, lang); } catch { /* 저장 못 해도 이번 화면은 바뀜 */ }
  if (typeof document !== 'undefined') document.documentElement.lang = lang;
  listeners.forEach(listener => listener());
}

export function useLang() {
  return useSyncExternalStore(listener => { listeners.add(listener); return () => listeners.delete(listener); }, getLang);
}

export function t(text) {
  return lang === 'en' ? WORDS[text] ?? text : text;
}

// 같은 한국어가 자리마다 다른 영어여야 할 때: tc('관리', 'column') → CONTEXT['column::관리'] ('Actions'), 없으면 t('관리')
export function tc(text, context) {
  return lang === 'en' ? CONTEXT[`${context}::${text}`] ?? t(text) : text;
}

// 문구 안에 값이 들어가는 경우: tf('안 읽은 알림 {n}개', { n: 3 }) → 'Unread alerts: 3'
// 사전에는 {이름} 자리를 그대로 둔 문구를 넣는다.
export function tf(text, values = {}) {
  return t(text).replace(/\{(\w+)\}/g, (whole, key) => (key in values ? String(values[key]) : whole));
}

// 한국어 문구 → 영어. 사전에 없는 문구는 한국어로 보인다 (빠뜨려도 화면이 깨지지 않음).
const EN = {
  // 사용자 메뉴
  '작업 채팅': 'Chat',
  '에이전트와 대화': 'Talk to your agents',
  '에이전트 만들기': 'Create Agent',
  '자연어로 초안 생성': 'Draft from a description',
  '에이전트 목록': 'Agents',
  '내 것·공유받은 것': 'Mine & shared with me',
  '알림함': 'Inbox',
  '만기 알림·고객 안내 결과': 'Alerts & notice results',
  '작업 결과': 'Outputs',
  '에이전트가 만든 결과 확인·다운로드': 'Review & download outputs',
  '공유 요청': 'Share Requests',
  '승인·요청 내역': 'Approvals & requests',
  '시나리오 템플릿': 'Templates',
  '사전 구성으로 시작': 'Start from a preset',
  '도구 목록': 'Tools',
  '등록된 도구 보기': 'Registered tools',
  '사내 문서': 'Knowledge',
  '검색할 수 있는 문서 보기': 'Searchable documents',
  // 관리자 메뉴
  '홈': 'Home',
  '운영 현황': 'Operations overview',
  '에이전트 관리': 'Agent Management',
  '부서·공유 범위·권한 등급': 'Department, scope & grade',
  '공유 요청 승인': 'Share Approvals',
  '대기 요청·승인 및 반려 이력': 'Pending & past decisions',
  '구성원': 'Members',
  '부서·직급·권한 등급': 'Department, position & grade',
  '도구 관리': 'Tool Management',
  '도구별 활성 상태': 'Enable or disable tools',
  '사내 문서 관리': 'Knowledge Management',
  '문서 조회·등록': 'Browse & register documents',
  '관리': 'Access Control',
  '구성원 정보와 페이지·기능 권한 설정': 'Member info, page & feature permissions',
  '사용자 로그': 'Activity Logs',
  '기간·부서·구성원별 활동': 'Activity by period, department & member',
  // 왼쪽 메뉴·위쪽 줄
  '사내 업무 에이전트': 'Enterprise Agent Platform',
  '메뉴 펼치기': 'Expand menu',
  '메뉴 접기': 'Collapse menu',
  '관리자 메뉴': 'Admin menu',
  '사용자 메뉴': 'User menu',
  '최근 대화': 'Recent chats',
  '시작한 대화가 여기에 표시됩니다.': 'Your chats will appear here.',
  '사용할 수 없는 에이전트': 'Unavailable agent',
  '대화 지우기': 'Delete chat',
  '로그아웃': 'Log out',
  '라이트 모드로': 'Switch to light mode',
  '다크 모드로': 'Switch to dark mode',
  '닫기': 'Close',
  '볼 수 있는 페이지가 없습니다.': 'There are no pages you can access.',
  '계정 권한을 확인하는 중입니다.': 'Checking your permissions…',
  // 페이지 설명
  '필요한 역할을 설명하면 LLM이 이름, 프롬프트, 도구를 골라 초안을 만듭니다.': 'Describe the role you need and the LLM drafts a name, prompt and tools.',
  '에이전트를 만들 방식을 선택하세요.': 'Choose how to create your agent.',
  '내가 만든 에이전트와 공유받은 에이전트를 관리하세요. 부서장은 부서원의 에이전트를 비활성화할 수 있습니다.': 'Manage the agents you built and the ones shared with you. Department heads can disable their members’ agents.',
  '에이전트가 보낸 알림입니다. 본인 알림만 보입니다.': 'Alerts sent by agents. Only your own alerts are shown.',
  '에이전트가 내 작업에서 만든 보고서와 문서를 확인하고 PDF 또는 DOCX로 내려받을 수 있어요.': 'Review reports and documents your agents produced, and download them as PDF or DOCX.',
  '부서·전사 공유는 바로 위 관리자가 승인해야 적용됩니다.': 'Department and company-wide sharing takes effect after your manager approves it.',
  '관리자가 미리 만든 업무 에이전트로 시작하세요. 고른 뒤 내용을 고쳐 내 에이전트로 저장합니다.': 'Start from agents prepared by admins. Pick one, adjust it, and save it as your own.',
  '관리자가 등록한 도구입니다. 에이전트를 만들 때 이 중에서 고릅니다.': 'Tools registered by admins. Choose from these when you build an agent.',
  '도구별 활성 상태를 관리합니다.': 'Turn each tool on or off.',
  '에이전트가 검색해서 답할 수 있는 사내 문서입니다. 지금은 전사 공개 문서만 보여 줍니다.': 'Internal documents agents can search to answer. Only company-wide documents are shown for now.',
  // 에이전트 만들기 방식
  '에이전트 만들기 방식': 'How to create an agent',
  '자연어': 'Natural language',
  '설명으로 에이전트 초안 만들기': 'Draft an agent from a description',
  '템플릿': 'Template',
  '시나리오 템플릿으로 시작하기': 'Start from a scenario template',
  '노드를 배치하고 연결하기': 'Place and connect nodes',
  '만들기 방식 선택': 'Choose a method',
  // 채팅 화면 틀 (입력·답변 내용은 한국어 그대로)
  '새 대화': 'New chat',
  '나': 'You',
  '오류': 'Error',
  '무엇을': 'What should',
  '맡겨 볼까요?': 'we work on?',
  '설명 없음': 'No description',
  '이렇게 시작해 보세요': 'Try one of these',
  '에이전트에게 작업을 요청하세요': 'Ask the agent for a task (Korean recommended)',
  '메시지': 'Message',
  '메시지 보내기': 'Send message',
  '파일 첨부': 'Attach files',
  '답을 만드는 중입니다…': 'Working on the answer…',
  '진행 과정': 'Steps',
  '진행 과정 접기': 'Hide steps',
  '파일을 업로드하는 중입니다…': 'Uploading files…',
  '파일 첨부 · 최대 5개, 각 20MB': 'Attach files · up to 5, 20MB each',
  '에이전트에 업로드 문서 읽기 도구를 추가해 주세요.': 'Add the document-reading tool to this agent.',
  '문서·이미지 첨부 가능 · 파일당 20MB, 최대 5개': 'Documents & images · up to 5 files, 20MB each',
  '파일을 읽으려면 에이전트에 업로드 문서 읽기 도구를 추가하세요.': 'To read files, add the document-reading tool to this agent.',
  // 로그인
  'AGENT ARGUS': 'AGENT ARGUS',
  '믿고 맡기는': 'Delegate with',
  '사내 AI 에이전트': 'trusted in-house AI agents',
  '말로 설명하면 에이전트가 만들어지고, 회사가 허락한 도구와 문서 안에서만 일합니다.': 'Describe what you need and an agent is built for you — working only with the tools and documents your company allows.',
  '권한이 확인된 사용자만 접속할 수 있습니다. 접속과 작업은 기록됩니다.': 'Only authorized users can sign in. Access and actions are logged.',
  '사내망 전용': 'Internal network only',
  '로그인': 'Sign in',
  '사내 계정(사번)으로 로그인하세요.': 'Sign in with your employee ID.',
  '사번': 'Employee ID',
  '비밀번호': 'Password',
  '예: E1001': 'e.g. E1001',
  '비밀번호 숨기기': 'Hide password',
  '비밀번호 보기': 'Show password',
  '확인 중': 'Signing in…',
  '비밀번호를 잊었거나 계정이 잠기면(5회 실패 시 10분) 관리자에게 문의하세요.': 'Forgot your password or locked out (10 minutes after 5 failed attempts)? Contact your administrator.',
  '사번과 비밀번호를 입력해 주세요.': 'Enter your employee ID and password.',
  // 로그인 왼쪽 흐름 그림
  '사내 계정 · 세션': 'Company account · session',
  '권한 엔진': 'Policy engine',
  '부서 · 역할 · 보안등급': 'Dept · role · clearance',
  'AI 오케스트레이터': 'AI orchestrator',
  '사내 문서 검색': 'Doc search',
  '규정 · 매뉴얼 RAG': 'Policies · manuals RAG',
  '업무 시스템 조회': 'Business data',
  'ERP · CRM 연동': 'ERP · CRM',
  '외부 데이터': 'External data',
  '공공 API · 지표': 'Public APIs · indicators',
  '문서 생성': 'Doc builder',
  '보고서 · PDF · DOCX': 'Reports · PDF · DOCX',
  '메일 · 알림': 'Mail · alerts',
  '승인 후 발송': 'Sent after approval',
  '답변 검증': 'Answer check',
  '근거 · 숫자 대조': 'Sources · numbers',
  '감사 로그 · 누가 · 언제 · 무엇을 · 허용/거부 — 전 구간 기록': 'Audit log · who · when · what · allow/deny — every step recorded',
  '권한은 코드가 막고, 숫자는 툴이 계산하고, 모든 단계는 기록됩니다.': 'Code enforces permissions, tools do the math, and every step is logged.',
  // 언어 전환 버튼
  '언어': 'Language',
};

// 1단계(위) + 2단계(파일 묶음별 사전). 같은 문구가 겹치면 뒤의 것이 이긴다.
// 묶음끼리 번역이 달랐던 단어는 여기서 하나로 정한다 (마지막에 덮어씀).
const FIXED = {
  '조회': 'Read', '부서 공유': 'Department', '전사 공유': 'Company-wide', '비활성': 'Inactive', '도구': 'Tools',
  '보냄': 'Sent', '자세히': 'Details', '승인': 'Approve', '반려': 'Reject', '공유 범위': 'Share scope',
  '이 에이전트로 작업': 'Chat with this agent', '템플릿 사용': 'Use template', '부서 {id}': 'Dept {id}',
};
const WORDS = { ...EN, ...mainWords, ...workflowWords, ...adminWords, ...miscWords, ...FIXED };

// 자리별 번역 (tc). 키 = '자리::한국어'
const CONTEXT = {
  'button::조회': 'Search',
  'column::관리': 'Actions',
  'log::로그인': 'Login', 'log::로그아웃': 'Logout', 'log::승인': 'Approved', 'log::반려': 'Rejected',
  'status::승인': 'Approved', 'status::반려': 'Rejected',
  'single::도구': 'Tool',
  'palette::기본': 'Basic',
};
