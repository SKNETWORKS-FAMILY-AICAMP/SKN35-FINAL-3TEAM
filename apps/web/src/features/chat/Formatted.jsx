// 답 본문 그리기. HTML 은 해석하지 않는다.
import React from 'react';
import ReactMarkdown from 'react-markdown';
import remarkGfm from 'remark-gfm';
import { isReportDocument } from '../../lib/events';
import { CiteMark } from './Evidence';

// **굵게**, `코드`, 근거 번호 [1] 만 표시. \( \* 처럼 역슬래시로 막은 기호는 기호 그대로 (규정 원문 인용)
const ESCAPED = /\\([\\`*_{}[\]()<>#|])/g;
export function RichText({ text }) {
  return text.split(/(\\[\\`*_{}[\]()<>#|]|\*\*(?:\\.|[^\n])+?\*\*|`[^`]+`|\s?\[\d{1,2}\])/g).map((part, index) => {
    if (part.length === 2 && part[0] === '\\') return part[1];
    const cite = part.match(/^\s?\[(\d{1,2})\]$/);
    if (cite) return <CiteMark key={index} n={Number(cite[1])} fallback={part} />;
    if (part.startsWith('**') && part.endsWith('**') && part.length > 4) return <strong key={index}>{part.slice(2, -2).replace(ESCAPED, '$1')}</strong>;
    if (part.startsWith('`') && part.endsWith('`') && part.length > 2) return <code key={index}>{part.slice(1, -1)}</code>;
    return part;
  });
}

const tableCells = line => line.replace(/^\|/, '').replace(/\|$/, '').split('|').map(cell => cell.trim());

// 문단·목록·제목(#)·인용(>)·표(| 칸 |)
// hideCitation: 답 아래 근거 목록이 따로 나오면 본문의 "근거:" 줄은 그리지 않는다 (같은 내용이 두 번 나오지 않게)
export function Formatted({ text, hideCitation = false }) {
  const blocks = [];
  for (const raw of (text ?? '').split('\n')) {
    const line = raw.trim();
    const last = blocks[blocks.length - 1];
    if (/^\|.*\|$/.test(line)) {
      if (last?.kind === 'table') last.items.push(line); else blocks.push({ kind: 'table', items: [line] });
      continue;
    }
    const heading = line.match(/^(#{1,4})\s+(.*)$/);
    if (heading) { blocks.push({ kind: 'h', level: heading[1].length, items: [heading[2]] }); continue; }
    const quoted = line.match(/^>\s?(.*)$/);
    if (quoted) {
      if (last?.kind === 'quote') last.items.push(quoted[1]); else blocks.push({ kind: 'quote', items: [quoted[1]] });
      continue;
    }
    const bullet = line.match(/^[-*•]\s+(.*)$/);
    const numbered = line.match(/^\d+[.)]\s+(.*)$/);
    const kind = bullet ? 'ul' : numbered ? 'ol' : line ? 'p' : 'gap';
    const body = bullet?.[1] ?? numbered?.[1] ?? line;
    if ((kind === 'ul' || kind === 'ol') && last?.kind === kind) last.items.push(body);
    else if (kind !== 'gap') blocks.push({ kind, items: [body] });
  }
  return <div className="prose">{blocks.map((block, index) => {
    if (block.kind === 'ul') return <ul key={index}>{block.items.map((item, i) => <li key={i}><RichText text={item} /></li>)}</ul>;
    if (block.kind === 'ol') return <ol key={index}>{block.items.map((item, i) => <li key={i}><RichText text={item} /></li>)}</ol>;
    if (block.kind === 'h') return <p key={index} className={'prose-heading level-' + block.level}><RichText text={block.items[0]} /></p>;
    if (block.kind === 'quote') return <blockquote key={index}>{block.items.map((item, i) => <p key={i}><RichText text={item} /></p>)}</blockquote>;
    if (block.kind === 'table') {
      const rows = block.items.map(tableCells);
      const ruleAt = rows.findIndex(cells => cells.every(cell => /^:?-{2,}:?$/.test(cell)));
      const align = ruleAt >= 0 ? rows[ruleAt].map(cell => cell.endsWith(':') ? 'right' : 'left') : [];
      const head = ruleAt === 1 ? rows[0] : null;
      const body = rows.filter((_, i) => i !== ruleAt && !(head && i === 0));
      return <div key={index} className="prose-table"><table>
        {head && <thead><tr>{head.map((cell, i) => <th key={i} style={{ textAlign: align[i] }}><RichText text={cell} /></th>)}</tr></thead>}
        <tbody>{body.map((cells, r) => <tr key={r}>{cells.map((cell, i) => <td key={i} style={{ textAlign: align[i] }}><RichText text={cell} /></td>)}</tr>)}</tbody>
      </table></div>;
    }
    const [line] = block.items;
    if (/^\**근거\**\s*[:：]/.test(line)) return hideCitation ? null : <p key={index} className="prose-cite"><RichText text={line} /></p>;
    return <p key={index}><RichText text={line} /></p>;
  })}</div>;
}

// 저장한 리포트: 구조화 문서면 블록대로, 과거 리포트는 Markdown 으로
export function ReportContent({ document, markdown }) {
  if (isReportDocument(document)) return <div className="prose report">{document.blocks.map((block, index) => {
    if (block.type === 'heading') return React.createElement('h' + (block.level + 1), { key: index }, block.text);
    if (block.type === 'paragraph') return <p key={index}>{block.text}</p>;
    if (block.type === 'notice') return <blockquote key={index}><p>{block.text}</p></blockquote>;
    if (block.type === 'field') return <p key={index} className="report-field"><span>{block.label}</span>{block.value}</p>;
    if (block.type === 'list') return <ul key={index}>{block.items.map((item, i) => <li key={i}>{item}</li>)}</ul>;
    return <div className="prose-table" key={index}><table>
      <thead><tr>{block.columns.map((cell, i) => <th scope="col" key={i}>{cell}</th>)}</tr></thead>
      <tbody>{block.rows.map((row, i) => <tr key={i}>{row.map((cell, j) => <td key={j}>{cell}</td>)}</tr>)}</tbody>
    </table></div>;
  })}</div>;
  return <div className="prose report"><ReactMarkdown remarkPlugins={[remarkGfm]} skipHtml
    components={{ img: ({ alt }) => <span>[이미지: {alt || '첨부 이미지'}]</span>, table: props => <div className="prose-table"><table {...props} /></div> }}
  >{markdown}</ReactMarkdown></div>;
}
