// 페이지별 기능 권한 키 (서버 page_permissions 와 같은 이름). 키는 "페이지.기능", 페이지 보기는 "페이지".
const requestFeatures = [
  ['sent', '보낸 요청 확인'],
  ['received', '받은 요청 확인'],
  ['approve', '요청 승인'],
  ['reject', '요청 반려'],
];

export const featuresByPage = {
  inbox: [...requestFeatures, ['alerts', '업무 알림 조회'], ['delete', '업무 알림 삭제']],
  shares: requestFeatures,
  chat: [['send', '메시지 보내기'], ['attach', '파일 첨부'], ['history_delete', '최근 대화 삭제']],
  create: [['draft', '초안 생성'], ['save', '에이전트 저장']],
  agents: [['run', '이 에이전트로 작업'], ['edit', '변경사항 저장'], ['share', '공유 요청'],
    ['unshare', '공유 해제'], ['disable', '비활성화'], ['enable', '활성화'], ['delete', '삭제']],
  documents: [['download', '문서 다운로드'], ['delete', '문서 삭제']],
  templates: [['use', '템플릿 사용']],
  tools: [['search', '도구 검색'], ['detail', '도구 설명 자세히 보기']],
};

export const featuresOf = page => [['', '페이지 보기'], ...(featuresByPage[page] ?? [])];
export const permissionKey = (page, feature) => feature ? `${page}.${feature}` : page;
