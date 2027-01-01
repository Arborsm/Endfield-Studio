/**
 * Clean, zero-dependency, XSS-safe Markdown renderer for release notes & historical changelogs.
 * Supports headings (h1-h4), nested unordered/ordered lists, blockquotes, fenced code blocks,
 * horizontal rules, and inline formatting (**bold**, *italic*, ~~strike~~, `code`, safe links).
 */
import type { ReactNode } from 'react';

export type MarkdownBlock =
  | { kind: 'heading'; level: 1 | 2 | 3 | 4; text: string }
  | { kind: 'paragraph'; text: string }
  | { kind: 'blockquote'; lines: string[] }
  | { kind: 'code'; lang: string; code: string }
  | { kind: 'hr' }
  | { kind: 'list'; ordered: boolean; items: MarkdownListItem[] }
  | { kind: 'table'; headers: string[]; rows: string[][] };

export interface MarkdownListItem {
  text: string;
  children: MarkdownListItem[];
  childrenOrdered?: boolean;
}

const HEADING_RE = /^(#{1,4})\s+(.+?)\s*#*\s*$/;
const FENCE_RE = /^```([\w-]*)\s*$/;
const HR_RE = /^(?:---+|\*\*\*+|___+)\s*$/;
const UL_RE = /^(\s*)[-*+]\s+(.*)$/;
const OL_RE = /^(\s*)\d+[.)]\s+(.*)$/;
const BQ_RE = /^>\s?(.*)$/;
const TABLE_SEP_RE = /^\|?\s*:?-{3,}:?\s*(?:\|\s*:?-{3,}:?\s*)+\|?$/;

function splitTableRow(line: string): string[] {
  const trimmed = line.trim().replace(/^\|/, '').replace(/\|$/, '');
  return trimmed.split('|').map((cell) => cell.trim());
}

function isTableStart(lines: string[], idx: number): boolean {
  if (idx + 1 >= lines.length) return false;
  const header = lines[idx].trim();
  const sep = lines[idx + 1].trim();
  return header.includes('|') && TABLE_SEP_RE.test(sep);
}

function measureIndent(raw: string): number {
  let n = 0;
  for (const ch of raw) {
    n += ch === '\t' ? 2 : 1;
  }
  return n;
}

function parseListBlock(
  lines: string[],
  startIdx: number,
): { block: Extract<MarkdownBlock, { kind: 'list' }>; nextIdx: number } {
  const firstUl = UL_RE.exec(lines[startIdx]);
  const firstOl = OL_RE.exec(lines[startIdx]);
  const rootOrdered = Boolean(!firstUl && firstOl);
  const rootItems: MarkdownListItem[] = [];
  const stack: Array<{ indent: number; items: MarkdownListItem[] }> = [
    { indent: -1, items: rootItems },
  ];

  let i = startIdx;
  while (i < lines.length) {
    const line = lines[i];
    if (!line.trim()) {
      // Allow a single blank line inside a list only if the next non-blank line continues the list
      let look = i + 1;
      while (look < lines.length && !lines[look].trim()) look++;
      if (look < lines.length && (UL_RE.test(lines[look]) || OL_RE.test(lines[look]))) {
        i = look;
        continue;
      }
      break;
    }
    const ul = UL_RE.exec(line);
    const ol = !ul ? OL_RE.exec(line) : null;
    if (!ul && !ol) {
      // Indented continuation paragraph belonging to the latest list item
      if (/^\s{2,}\S/.test(line) && stack.length > 0) {
        const curList = stack[stack.length - 1].items;
        if (curList.length > 0) {
          curList[curList.length - 1].text += ` ${line.trim()}`;
          i++;
          continue;
        }
      }
      break;
    }
    const indent = measureIndent((ul ?? ol)![1]);
    const text = (ul ?? ol)![2].trim();
    const isOrdered = Boolean(ol);

    while (stack.length > 1 && indent <= stack[stack.length - 1].indent) {
      stack.pop();
    }
    const top = stack[stack.length - 1];
    if (indent > top.indent && top.items.length > 0) {
      const parentItem = top.items[top.items.length - 1];
      if (!parentItem.children.length) {
        parentItem.childrenOrdered = isOrdered;
      }
      const nextItem: MarkdownListItem = { text, children: [] };
      parentItem.children.push(nextItem);
      stack.push({ indent, items: parentItem.children });
    } else {
      const nextItem: MarkdownListItem = { text, children: [] };
      top.items.push(nextItem);
      if (top.indent === -1) {
        stack[0] = { indent, items: top.items };
      }
    }
    i++;
  }

  return {
    block: { kind: 'list', ordered: rootOrdered, items: rootItems },
    nextIdx: i,
  };
}

export function parseMarkdownBlocks(raw: string): MarkdownBlock[] {
  const lines = String(raw || '').replace(/\r\n?/g, '\n').split('\n');
  const blocks: MarkdownBlock[] = [];
  let i = 0;

  while (i < lines.length) {
    const line = lines[i];
    const trimmed = line.trim();
    if (!trimmed) {
      i++;
      continue;
    }

    const fence = FENCE_RE.exec(trimmed);
    if (fence) {
      const lang = fence[1] || '';
      const codeLines: string[] = [];
      i++;
      while (i < lines.length && !FENCE_RE.test(lines[i].trim())) {
        codeLines.push(lines[i]);
        i++;
      }
      if (i < lines.length) i++;
      blocks.push({ kind: 'code', lang, code: codeLines.join('\n') });
      continue;
    }

    if (HR_RE.test(trimmed)) {
      blocks.push({ kind: 'hr' });
      i++;
      continue;
    }

    const heading = HEADING_RE.exec(trimmed);
    if (heading) {
      blocks.push({
        kind: 'heading',
        level: Math.min(4, Math.max(1, heading[1].length)) as 1 | 2 | 3 | 4,
        text: heading[2].trim(),
      });
      i++;
      continue;
    }

    if (BQ_RE.test(trimmed)) {
      const bqLines: string[] = [];
      while (i < lines.length) {
        const m = BQ_RE.exec(lines[i].trim());
        if (!m) break;
        bqLines.push(m[1]);
        i++;
      }
      blocks.push({ kind: 'blockquote', lines: bqLines });
      continue;
    }

    if (isTableStart(lines, i)) {
      const headers = splitTableRow(lines[i]);
      i += 2; // skip header + separator
      const rows: string[][] = [];
      while (i < lines.length) {
        const rowLine = lines[i].trim();
        if (!rowLine || !rowLine.includes('|')) break;
        rows.push(splitTableRow(rowLine));
        i++;
      }
      blocks.push({ kind: 'table', headers, rows });
      continue;
    }

    if (UL_RE.test(line) || OL_RE.test(line)) {
      const { block, nextIdx } = parseListBlock(lines, i);
      blocks.push(block);
      i = nextIdx;
      continue;
    }

    const paraLines: string[] = [];
    while (i < lines.length) {
      const cur = lines[i];
      const curTrim = cur.trim();
      if (
        !curTrim ||
        HEADING_RE.test(curTrim) ||
        FENCE_RE.test(curTrim) ||
        HR_RE.test(curTrim) ||
        BQ_RE.test(curTrim) ||
        isTableStart(lines, i) ||
        UL_RE.test(cur) ||
        OL_RE.test(cur)
      ) {
        break;
      }
      paraLines.push(curTrim);
      i++;
    }
    if (paraLines.length) {
      blocks.push({ kind: 'paragraph', text: paraLines.join(' ') });
    }
  }

  return blocks;
}

export function isSafeMarkdownHref(href: string): boolean {
  const clean = href.trim();
  return /^https?:\/\//i.test(clean);
}

const INLINE_TOKEN_RE =
  /(`[^`\n]+`|\*\*[^*\n]+?\*\*|__[^_\n]+?__|~~[^~\n]+?~~|\*[^*\n]+?\*|\[([^\]\n]+)\]\(([^)\s]+)\))/g;

export function renderInlineMarkdown(text: string, keyPrefix = 'md'): ReactNode[] {
  const nodes: ReactNode[] = [];
  let lastIndex = 0;
  let tokenIdx = 0;

  for (const match of text.matchAll(INLINE_TOKEN_RE)) {
    const start = match.index ?? 0;
    if (start > lastIndex) {
      nodes.push(text.slice(lastIndex, start));
    }
    const token = match[0];
    const k = `${keyPrefix}-${tokenIdx++}`;

    if (token.startsWith('`') && token.endsWith('`')) {
      nodes.push(
        <code key={k} className="studio-md-code">
          {token.slice(1, -1)}
        </code>,
      );
    } else if (
      (token.startsWith('**') && token.endsWith('**')) ||
      (token.startsWith('__') && token.endsWith('__'))
    ) {
      nodes.push(<strong key={k}>{renderInlineMarkdown(token.slice(2, -2), k)}</strong>);
    } else if (token.startsWith('~~') && token.endsWith('~~')) {
      nodes.push(<del key={k}>{renderInlineMarkdown(token.slice(2, -2), k)}</del>);
    } else if (token.startsWith('*') && token.endsWith('*')) {
      nodes.push(<em key={k}>{renderInlineMarkdown(token.slice(1, -1), k)}</em>);
    } else if (match[2] !== undefined && match[3] !== undefined) {
      const label = match[2];
      const href = match[3];
      if (isSafeMarkdownHref(href)) {
        nodes.push(
          <a
            key={k}
            href={href}
            target="_blank"
            rel="noopener noreferrer"
            className="studio-md-link"
          >
            {renderInlineMarkdown(label, k)}
          </a>,
        );
      } else {
        nodes.push(label);
      }
    } else {
      nodes.push(token);
    }

    lastIndex = start + token.length;
  }

  if (lastIndex < text.length) {
    nodes.push(text.slice(lastIndex));
  }
  return nodes;
}

function renderListItems(
  items: MarkdownListItem[],
  ordered: boolean,
  keyPrefix: string,
): ReactNode {
  const Tag = ordered ? 'ol' : 'ul';
  return (
    <Tag className="studio-md-list">
      {items.map((item, idx) => {
        const k = `${keyPrefix}-${idx}`;
        return (
          <li key={k}>
            <span>{renderInlineMarkdown(item.text, k)}</span>
            {item.children.length > 0
              ? renderListItems(item.children, Boolean(item.childrenOrdered), `${k}-c`)
              : null}
          </li>
        );
      })}
    </Tag>
  );
}

export function MarkdownView({
  markdown,
  compact = false,
  className = '',
}: {
  markdown: string;
  compact?: boolean;
  className?: string;
}) {
  const blocks = parseMarkdownBlocks(markdown);
  if (!blocks.length) return null;

  return (
    <div
      className={`studio-md${compact ? ' studio-md-compact' : ''}${className ? ` ${className}` : ''}`}
    >
      {blocks.map((block, idx) => {
        const k = `b-${idx}`;
        switch (block.kind) {
          case 'heading': {
            const Tag = (`h${block.level}` as 'h1' | 'h2' | 'h3' | 'h4');
            return (
              <Tag key={k} className={`studio-md-h${block.level}`}>
                {renderInlineMarkdown(block.text, k)}
              </Tag>
            );
          }
          case 'paragraph':
            return (
              <p key={k} className="studio-md-p">
                {renderInlineMarkdown(block.text, k)}
              </p>
            );
          case 'blockquote':
            return (
              <blockquote key={k} className="studio-md-quote">
                {block.lines.map((l, li) => (
                  <p key={`${k}-${li}`}>{renderInlineMarkdown(l, `${k}-${li}`)}</p>
                ))}
              </blockquote>
            );
          case 'code':
            return (
              <pre key={k} className="studio-md-pre">
                <code>{block.code}</code>
              </pre>
            );
          case 'hr':
            return <hr key={k} className="studio-md-hr" />;
          case 'list':
            return <div key={k}>{renderListItems(block.items, block.ordered, k)}</div>;
          case 'table':
            return (
              <div key={k} className="studio-md-table-wrap">
                <table className="studio-md-table">
                  <thead>
                    <tr>
                      {block.headers.map((h, hi) => (
                        <th key={`${k}-h-${hi}`}>{renderInlineMarkdown(h, `${k}-h-${hi}`)}</th>
                      ))}
                    </tr>
                  </thead>
                  <tbody>
                    {block.rows.map((row, ri) => (
                      <tr key={`${k}-r-${ri}`}>
                        {block.headers.map((_h, ci) => (
                          <td key={`${k}-r-${ri}-c-${ci}`}>
                            {renderInlineMarkdown(row[ci] ?? '', `${k}-r-${ri}-c-${ci}`)}
                          </td>
                        ))}
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            );
        }
      })}
    </div>
  );
}
