import { describe, expect, it } from 'vitest';
import { isSafeMarkdownHref, parseMarkdownBlocks } from './MarkdownView';

describe('MarkdownView parser & safety', () => {
  it('parses headings, blockquotes, fenced code, and nested lists from CHANGELOG format', () => {
    const sample = [
      '### 新增与优化',
      '',
      '> **PS**：测试说明引用',
      '',
      '- **可视化效果工坊**：顶部新增工坊',
      '  - **子项 A**：支持 `1024×1024` 绘制',
      '  - **子项 B**：支持 [链接](https://example.com)',
      '- **第二项**：简单说明',
      '',
      '```bash',
      'echo hello',
      '```',
    ].join('\n');

    const blocks = parseMarkdownBlocks(sample);
    expect(blocks.map((b) => b.kind)).toEqual(['heading', 'blockquote', 'list', 'code']);
    const list = blocks[2];
    expect(list.kind).toBe('list');
    if (list.kind === 'list') {
      expect(list.items).toHaveLength(2);
      expect(list.items[0].children).toHaveLength(2);
      expect(list.items[0].children[0].text).toContain('`1024×1024`');
    }
  });

  it('rejects non-http(s) links to prevent XSS', () => {
    expect(isSafeMarkdownHref('https://github.com/Arborsm/Endfield-Studio')).toBe(true);
    expect(isSafeMarkdownHref('http://localhost:3000')).toBe(true);
    expect(isSafeMarkdownHref('javascript:alert(1)')).toBe(false);
    expect(isSafeMarkdownHref('data:text/html,<script>alert(1)</script>')).toBe(false);
  });

  it('parses GFM pipe tables cleanly instead of flattening them into paragraphs', () => {
    const sample = [
      '1. 部件选择',
      '',
      '| 部件 | 判定 | 处理 |',
      '| --- | --- | --- |',
      '| `PartC1` | 长裙 | 已求解 |',
      '| `PartC0` | 身体素体 | 跳过 |',
    ].join('\n');
    const blocks = parseMarkdownBlocks(sample);
    expect(blocks.map((b) => b.kind)).toEqual(['list', 'table']);
    const tbl = blocks[1];
    expect(tbl.kind).toBe('table');
    if (tbl.kind === 'table') {
      expect(tbl.headers).toEqual(['部件', '判定', '处理']);
      expect(tbl.rows).toHaveLength(2);
      expect(tbl.rows[0][0]).toBe('`PartC1`');
    }
  });
});
