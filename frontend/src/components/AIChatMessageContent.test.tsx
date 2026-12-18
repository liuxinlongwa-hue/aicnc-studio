import React from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import { describe, expect, it } from 'vitest';
import { AIChatMessageContent, AIStreamStatus } from './AIChatMessageContent';

/** 取 data-testid 对应元素的开始标签（轻量解析，避免为布局断言引入 jsdom）。 */
function openingTagOf(html: string, testId: string): string {
  const marker = `data-testid="${testId}"`;
  const at = html.indexOf(marker);
  expect(at, `缺少 data-testid=${testId}`).toBeGreaterThanOrEqual(0);
  const start = html.lastIndexOf('<', at);
  const end = html.indexOf('>', at);
  return html.slice(start, end + 1);
}

function classesOf(html: string, testId: string): string[] {
  const m = openingTagOf(html, testId).match(/class="([^"]*)"/);
  return (m?.[1] ?? '').split(/\s+/).filter(Boolean);
}

const SUMMARY = '已清空全部，保留禁用占位特征';
const SELF_CHECK_PASS = '🔍 自检通过（数量 / 孔位 / 尺寸与要求一致）';

describe('AI 对话卡片正文：summary 与自检纵向排布', () => {
  it('「已清空全部…」与「自检通过」不再并排挤在同一 flex 行', () => {
    const html = renderToStaticMarkup(
      <AIChatMessageContent text={SUMMARY} selfCheck={[]} />,
    );
    expect(html).toContain(SUMMARY);
    expect(html).toContain(SELF_CHECK_PASS);

    // 正文 + 自检同在一个纵向 flex 容器中，自检另起一行排在 summary 之后。
    const contentClasses = classesOf(html, 'ai-chat-message-content');
    expect(contentClasses).toContain('flex-col');
    expect(contentClasses).toEqual(expect.arrayContaining(['min-w-0', 'flex-1']));
    expect(html.indexOf('data-testid="ai-chat-message-text"')).toBeLessThan(
      html.indexOf('data-testid="ai-chat-message-self-check"'),
    );
  });

  it('长文本可折行：break-words + pre-wrap，不使用 nowrap / truncate', () => {
    const longText = '已清空全部，保留禁用占位特征；' + '超长连续内容'.repeat(40) + 'END';
    const html = renderToStaticMarkup(
      <AIChatMessageContent text={longText} selfCheck={['说 4 个孔，实际有 3 个孔']} />,
    );
    expect(classesOf(html, 'ai-chat-message-text')).toEqual(
      expect.arrayContaining(['break-words', 'whitespace-pre-wrap']),
    );
    expect(html).not.toContain('whitespace-nowrap');
    expect(html).not.toContain('truncate');
  });

  it('自检发现不一致时显示告警块（同样可换行）', () => {
    const issues = ['说 4 个孔，实际有 3 个孔', '要求 Ø8 的孔，实际孔径是 [6.0]'];
    const html = renderToStaticMarkup(<AIChatMessageContent text={SUMMARY} selfCheck={issues} />);
    expect(html).toContain('⚠ 自检：说 4 个孔，实际有 3 个孔 · 要求 Ø8 的孔，实际孔径是 [6.0]');
    expect(html).not.toContain(SELF_CHECK_PASS);
    expect(classesOf(html, 'ai-chat-message-self-check')).toEqual(
      expect.arrayContaining(['break-words', 'whitespace-pre-wrap']),
    );
  });

  it('展开明细排在正文/自检之后，收起时不渲染', () => {
    const detail = ['删除 4 个旧特征', '重建 1 个通孔'];
    const collapsed = renderToStaticMarkup(
      <AIChatMessageContent text={SUMMARY} selfCheck={[]} detail={detail} detailExpanded={false} />,
    );
    expect(collapsed).not.toContain('data-testid="ai-chat-message-detail"');

    const expanded = renderToStaticMarkup(
      <AIChatMessageContent text={SUMMARY} selfCheck={[]} detail={detail} detailExpanded />,
    );
    expect(expanded).toContain('删除 4 个旧特征');
    expect(expanded.indexOf('data-testid="ai-chat-message-self-check"')).toBeLessThan(
      expanded.indexOf('data-testid="ai-chat-message-detail"'),
    );
  });
});

describe('AI 流式推理状态行', () => {
  it('流式预览另起一行、不再左右对挤，也不被 truncate 截断', () => {
    const preview = '已清空零件实体与毛坯恢复空白建模环境正在更新 3D 模型';
    const html = renderToStaticMarkup(<AIStreamStatus streamPreview={preview} />);
    expect(html).toContain('AI 正在理解并直接更新 3D 模型...');
    expect(html).toContain(preview);

    // 状态行改成 items-start 纵向列：文案在上，预览在下面的块级子元素里。
    expect(openingTagOf(html, 'ai-stream-status')).toContain('items-start');
    expect(html.indexOf('data-testid="ai-stream-status-text"')).toBeLessThan(
      html.indexOf('data-testid="ai-stream-preview"'),
    );
    expect(classesOf(html, 'ai-stream-body')).toEqual(
      expect.arrayContaining(['min-w-0', 'flex-1', 'flex-col']),
    );
    expect(classesOf(html, 'ai-stream-preview')).toEqual(
      expect.arrayContaining(['break-words', 'whitespace-pre-wrap']),
    );
    expect(html).not.toContain('truncate');
    expect(html).not.toContain('whitespace-nowrap');
    expect(html).not.toContain('max-w-[380px]');
  });

  it('无流式预览时只显示状态文案', () => {
    const html = renderToStaticMarkup(<AIStreamStatus streamPreview="" />);
    expect(html).toContain('AI 正在理解并直接更新 3D 模型...');
    expect(html).not.toContain('ai-stream-preview');
    expect(openingTagOf(html, 'ai-stream-status')).toContain('role="status"');
  });
});