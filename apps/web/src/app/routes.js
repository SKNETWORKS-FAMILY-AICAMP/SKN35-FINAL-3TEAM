// 화면 목록. id 는 주소(#chat)이자 권한 키(permissions.chat)다 — 서버의 페이지 권한과 같은 이름을 쓴다.
import {
  Bell, BookOpen, Bot, CalendarClock, FolderOpen, LayoutDashboard, LayoutTemplate, ListChecks, MessageSquare,
  Share2, ShieldCheck, Sparkles, TrendingUp, UserRound, Workflow, Wrench, Inbox,
} from 'lucide-react';

export const userGroups = [
  { title: '업무', items: [
    { id: 'chat', name: '작업 채팅', icon: MessageSquare, description: '에이전트에게 업무를 맡기고 진행 과정을 확인합니다.' },
    { id: 'inbox', name: '알림함', icon: Bell, description: '에이전트가 보낸 만기 알림·고객 안내 결과와 공유 요청을 확인합니다. 본인 것만 보입니다.' },
    { id: 'documents', name: '내 문서', icon: FolderOpen, description: '에이전트가 양식으로 만든 문서입니다. PDF·DOCX 중 골라 받습니다.' },
  ] },
  { title: '에이전트', items: [
    { id: 'create', name: '에이전트 만들기', icon: Sparkles, description: '설명으로 초안을 만들거나, 템플릿·노드 배치로 시작합니다.' },
    { id: 'agents', name: '에이전트 목록', icon: Bot, description: '내가 만든 에이전트와 공유받은 에이전트를 관리합니다.' },
    { id: 'templates', name: '시나리오 템플릿', icon: LayoutTemplate, description: '관리자가 미리 만든 업무 에이전트로 시작합니다. 고른 뒤 고쳐서 내 에이전트로 저장합니다.' },
    { id: 'shares', name: '공유 요청', icon: Share2, description: '부서·전사 공유는 바로 위 관리자가 승인해야 적용됩니다.' },
  ] },
  { title: '자료', items: [
    { id: 'tools', name: '도구 목록', icon: Wrench, description: '관리자가 등록한 도구입니다. 에이전트를 만들 때 이 중에서 고릅니다.' },
    { id: 'knowledge', name: '사내 문서', icon: BookOpen, description: '에이전트가 검색해서 답할 수 있는 사내 문서입니다.' },
    { id: 'market', name: '금리·환율', icon: TrendingUp, description: '관리자 쪽이 평일 아침 수집해 사내 시장 DB에 넣은 환율·기준금리입니다. 기간을 골라 보고 CSV로 받습니다.' },
  ] },
];

export const adminGroups = [
  { title: '현황', items: [
    { id: 'admin-home', name: '운영 현황', icon: LayoutDashboard, description: '기간별 사용 통계와 부서별 에이전트 사용 현황입니다.' },
    { id: 'admin-logs', name: '사용자 로그', icon: ListChecks, description: '기간·부서·구성원별 활동 기록을 조회합니다.' },
  ] },
  { title: '에이전트 운영', items: [
    { id: 'admin-agents', name: '에이전트 관리', icon: Bot, description: '전체 에이전트의 부서·공유 범위·필요 등급을 보고 사용 여부를 정합니다.' },
    { id: 'admin-knowledge', name: '사내 문서 관리', icon: BookOpen, description: '에이전트가 검색하는 사내 문서를 올리고, 검색 가능 상태와 공개 범위를 확인합니다.' },
    { id: 'admin-shares', name: '공유 요청 승인', icon: Inbox, description: '부서·전사 공유 요청을 승인하거나 반려하고 처리 이력을 봅니다.' },
    { id: 'admin-templates', name: '템플릿 관리', icon: LayoutTemplate, description: '사용자가 에이전트를 시작할 때 고르는 시나리오 템플릿을 만들고 고칩니다.' },
    { id: 'admin-market', name: '시장 데이터', icon: TrendingUp, description: '금리·환율 수집 기록과 급변으로 보류된 값을 확인합니다. 지금 바로 수집할 수도 있습니다.' },
    { id: 'admin-schedules', name: '예약 작업', icon: CalendarClock, description: '평일 정해진 시각에 도는 작업입니다. 기다리지 않고 바로 실행할 수도 있습니다.' },
  ] },
  { title: '조직·권한', items: [
    { id: 'admin-members', name: '구성원', icon: UserRound, description: '구성원의 부서·직급·권한 등급과 개별 권한을 관리합니다.' },
    { id: 'admin-permissions', name: '권한 설정', icon: ShieldCheck, description: '권한 등급별로 사용자 페이지와 기능을 열고 닫습니다.' },
  ] },
  { title: '자원', items: [
    { id: 'admin-tools', name: '도구 관리', icon: Wrench, description: '도구별 활성 상태를 관리합니다. 끈 도구는 에이전트가 쓸 수 없습니다.' },
  ] },
];

export const userPages = userGroups.flatMap(group => group.items.map(item => ({ ...item, group: group.title })));
export const adminPages = adminGroups.flatMap(group => group.items.map(item => ({ ...item, group: group.title })));
export const developerPage = { id: 'developer', name: 'Workflow 편집', icon: Workflow, group: '에이전트' };

export function hashPage() {
  const route = location.hash.slice(1);
  return [...userPages, developerPage, ...adminPages].some(({ id }) => id === route) ? route : 'chat';
}
