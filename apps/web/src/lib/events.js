// 에이전트 답에 딸린 도구 실행 결과(tool_events)를 읽는 규칙들
import { failedToolSummary } from './tool-status';
import { parseJson } from './format';

const OPERATORS = { add: '+', subtract: '−', multiply: '×' };

// 도구 실행 한 건을 사람이 읽는 한 줄로. 모르는 도구는 결과 앞부분만.
export function eventSummary(event, denial) {
  if (!event.ok) return failedToolSummary(event, denial);
  const data = parseJson(event.result);
  const args = event.arguments ?? {};
  const name = event.tool_name;
  if (name === 'search_report_templates' && data?.matches) return `${data.matches.length}개 양식 찾음`;
  if (name === 'get_report_template' && data?.template) return `${data.template.name} · 버전 ${data.template.version} · 전체 항목 확인`;
  if (name === 'market_snapshot' && data?.fx) {
    return `${data.base_date} · ${data.fx.filter(item => !item.missing).length}개 통화${data.mode === 'replay' ? ' · 기록 재생' : ''}`;
  }
  if (name === 'save_morning_report' && data?.report_id) {
    return `${data.template?.name ? data.template.name + ' · ' : ''}${data.base_date} · 저장 완료${data.check?.passed ? ' · 요약 검사 통과' : ' · 요약 제외'}${data.mode === 'replay' ? ' · 기록 재생' : ''}`;
  }
  if (name === 'get_morning_report' && data?.report_id) return `${data.base_date} · 저장한 리포트 확인`;
  if (name === 'parse_doc' && data?.filename) {
    return `${data.filename} · ${data.read_status?.scope === 'selected_passages' ? '관련 문단 확인' : '읽기 완료'}${data.tables ? ` · 표 ${data.tables}개` : ''}${data.truncated ? ' · 일부만 읽음' : ''}`;
  }
  if (name === 'search_doc' && data?.matches) {
    return `"${args.query ?? data.query}" · ${data.matches.length ? data.matches.length + '건 찾음' : '찾지 못함'}`;
  }
  if (name === 'get_doc_chunk' && data?.title) return `${data.title} ${data.location ?? ''}`.trim();
  if (name === 'today' && data?.date) return `${data.date} ${data.weekday ?? ''}`.trim();
  if (OPERATORS[name]) return `${args.a} ${OPERATORS[name]} ${args.b} = ${event.result}`;
  if (name === 'fill_document' && data) return data.created ? `${data.document_title ?? '문서'} · 만듦` : (data.message ?? '만들 내용 없음');
  if (name === 'prepare_maturity_notices' && data) {
    return [`보낼 고객 ${data.count ?? data.notices?.length ?? 0}명`, data.already?.length && `이미 보냄 ${data.already.length}명`,
      data.skipped?.length && `이메일 없음 ${data.skipped.length}명`].filter(Boolean).join(' · ');
  }
  if (name === 'send_maturity_notice' && data?.sent) return `${data.customer} · 보냄`;
  if (name === 'loans_maturing' && Array.isArray(data?.items)) return `담당 대출 ${data.items.length}건`;
  if (data && typeof data === 'object') return '완료';
  return event.result.length > 60 ? event.result.slice(0, 60) + '…' : event.result;
}

export const DENIAL = { deny: '권한 없음', rejected: '승인 거절', timeout: '승인 시간 초과' };

// 문서가 만들어진 도구 결과 (document_id 가 있으면 PDF·DOCX 버튼)
export function documentsFromEvents(events = []) {
  const found = [];
  for (const event of events ?? []) {
    if (!event.ok) continue;
    const data = parseJson(event.result);
    if (data?.document_id) found.push({ document_id: data.document_id, title: data.document_title ?? '문서' });
  }
  return found;
}

// 저장/열람 도구가 돌려준 리포트 원문 (모델 답 대신 이것을 보여 준다)
export function savedReports(events = []) {
  const reports = new Map();
  for (const event of events ?? []) {
    if (!event.ok || !['save_morning_report', 'get_morning_report'].includes(event.tool_name)) continue;
    const data = parseJson(event.result);
    if (data && /^[0-9a-f]{32}$/.test(data.report_id) &&
      (isReportDocument(data.document) || (typeof data.markdown === 'string' && data.markdown.trim()))) {
      reports.set(data.report_id, data);
    }
  }
  return [...reports.values()];
}

export function isReportDocument(document) {
  if (document?.schema_version !== 1 || !Array.isArray(document.blocks) || document.blocks.length > 200) return false;
  return document.blocks.every(block => {
    if (!block || typeof block !== 'object') return false;
    if (['paragraph', 'notice'].includes(block.type)) return typeof block.text === 'string';
    if (block.type === 'heading') return [1, 2, 3].includes(block.level) && typeof block.text === 'string';
    if (block.type === 'field') return typeof block.label === 'string' && typeof block.value === 'string';
    if (block.type === 'list') return Array.isArray(block.items) && block.items.every(item => typeof item === 'string');
    return block.type === 'table' && Array.isArray(block.columns) && block.columns.length > 0 &&
      block.columns.every(cell => typeof cell === 'string') && Array.isArray(block.rows) &&
      block.rows.every(row => Array.isArray(row) && row.length === block.columns.length && row.every(cell => typeof cell === 'string'));
  });
}

// 마지막 금리·환율 조회 결과 (market_snapshot). 모양이 다르면 null
export function marketSnapshot(events = []) {
  for (const event of [...(events ?? [])].reverse()) {
    if (!event.ok || event.tool_name !== 'market_snapshot') continue;
    const data = parseJson(event.result);
    if (typeof data?.base_date === 'string' && Array.isArray(data.fx) && Array.isArray(data.rates) && typeof data.markdown === 'string') return data;
  }
  return null;
}

// 답 본문에서 조회 표를 뺀 나머지. 본문이 표로 시작하지 않으면 null → 카드를 쓰지 않는다
export function textAfterSnapshot(content, snapshot) {
  const body = (content ?? '').trim();
  const table = snapshot.markdown.trim();
  return table && body.startsWith(table) ? body.slice(table.length).trim() : null;
}

export const CITED = /(^|\n)\s*\**근거\**\s*[:：]/;
