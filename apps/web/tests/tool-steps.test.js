import test from 'node:test';
import assert from 'node:assert/strict';
import { createServer } from 'vite';

// events.js 는 확장자 없이 import 해서 Vite 로 불러온다
const server = await createServer({ server: { middlewareMode: true }, appType: 'custom', logLevel: 'silent' });
const events = await server.ssrLoadModule('/src/lib/events.js');
const { locationParts, queryTerms, toolSteps } = events;
await server.close();

const search = { call_id: 's', tool_name: 'search_doc', ok: true, arguments: { query: '신용정보는 얼마나 오래 보관해야 하나요?' },
  result: JSON.stringify({ matches: [
    { doc_id: '150', chunk_id: '3708', title: '개인신용정보관리및보호규정', location: '제1장 총칙 > 제3조(용어의 정의)' },
    { doc_id: '597', chunk_id: '4622', title: '보안업무규정', location: '제4장 문서보안 > 제45조' }] }) };
const read = { call_id: 'r', tool_name: 'get_doc_chunk', ok: true, arguments: { chunk_id: '3708' },
  result: JSON.stringify({ doc_id: '150', chunk_id: '3708', title: '개인신용정보관리및보호규정', location: '제1장 총칙 > 제3조(용어의 정의)', text: '제3조 …' }) };

test('검색 결과 중 원문까지 연 조항만 opened, 원문 열람은 실제 문단 글을 쓴다', () => {
  const [found, passage, other] = toolSteps([search, read, { call_id: 'x', tool_name: 'today', ok: true, result: '{}' }]);
  assert.equal(found.kind, 'search');
  assert.deepEqual(found.matches.map(match => match.opened), [true, false]);
  assert.equal(passage.kind, 'passage');
  assert.equal(passage.text, '제3조 …');
  assert.equal(toolSteps([search, read, { ...read, call_id: 'r2' }]).filter(step => step.kind === 'passage').length, 1);  // 같은 문단은 한 번
  const titled = { ...read, result: JSON.stringify({ ...JSON.parse(read.result), text: '제3조(용어의 정의)\n이 규정에서…' }) };
  assert.equal(toolSteps([titled])[0].text, '이 규정에서…');  // 제목과 겹치는 첫 줄은 뺀다
  assert.equal(other.kind, 'other');
});

test('실패했거나 모양이 다른 결과는 원문으로 보이지 않는다', () => {
  const [failed] = toolSteps([{ ...read, ok: false, result: 'error: 문단을 찾을 수 없습니다.' }]);
  assert.equal(failed.kind, 'other');
  assert.deepEqual(toolSteps(null), []);
});

test('조항 경로와 강조할 검색어', () => {
  assert.deepEqual(locationParts('제1장 총칙 > 제3조(용어의 정의)'), ['제1장 총칙', '제3조(용어의 정의)']);
  assert.deepEqual(locationParts(''), []);
  assert.deepEqual(queryTerms('여비 규정에서 숙박비 기준 알려줘'), ['여비', '규정', '숙박비', '기준']);
  assert.deepEqual(queryTerms('신용정보는 얼마나 오래 보관해야 하나요?'), ['신용정보', '오래', '보관']);
});

test('workSummary: 도구 칩 대신 한 줄 요약', () => {
  const ev = (tool_name, args, ok = true, display_name = tool_name) => ({ tool_name, display_name, arguments: args, ok, result: '' });
  assert.equal(events.workSummary([ev('search_doc', { query: 'q' }), ev('get_doc_chunk', { chunk_id: 1 }), ev('get_doc_chunk', { chunk_id: 2 }),
    ev('get_doc_chunk', { chunk_id: 1 })]), '사내 문서 검색 · 조항 2곳 확인');
  assert.equal(events.workSummary([ev('today', {}, true, '날짜 확인'), ev('multiply', {}, false, '곱셈')]), '날짜 확인 · 문제 1건');
  assert.equal(events.citedLines('① 첫 줄\n  ② 둘째 줄 \n').has('② 둘째 줄'), true);
});
