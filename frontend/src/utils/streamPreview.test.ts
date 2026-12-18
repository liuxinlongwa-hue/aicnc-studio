import { describe, expect, it } from 'vitest';
import { appendStreamPreview, displayableStreamDelta } from './streamPreview';

describe('streamPreview 过滤原始 JSON delta', () => {
  it('截图中的 JSON 片段绝不出现在状态预览里', () => {
    const leaked = 'titles":[],"datum_planes":[],"features":...';
    expect(displayableStreamDelta(leaked)).toBe('');
    expect(appendStreamPreview('', leaked)).toBe('');
  });

  it('完整/半个 JSON 对象、key、括号 token 都被拒绝', () => {
    for (const chunk of ['{"summary":"已清空"', '"summary"', 'datum_planes', '[]', ':', '"', '\\u5df2']) {
      expect(displayableStreamDelta(chunk)).toBe('');
    }
  });

  it('通过过滤的中文总结 delta 可以显示，并折叠空白', () => {
    expect(displayableStreamDelta('已清空零件实体与毛坯')).toBe('已清空零件实体与毛坯');
    expect(displayableStreamDelta(' 已 清空 \n 零件 ')).toBe('已 清空 零件');
  });

  it('追加时 JSON 片段不污染已有预览，并保留最近 maxLen 个字符', () => {
    let p = '';
    p = appendStreamPreview(p, '正在更新 3D 模型');
    p = appendStreamPreview(p, 'titles":[],"datum_planes":[]');
    expect(p).toBe('正在更新 3D 模型');
    p = appendStreamPreview(p, '，稍候');
    expect(p).toBe('正在更新 3D 模型，稍候');
    expect(appendStreamPreview('', '一二三四五六七八九十', 4)).toBe('七八九十');
  });

  it('模拟真实 delta 流：只留下中文 summary 片段，不出现 JSON 字符', () => {
    const deltas = ['{', '"summary":"', '已清空零件实体与毛坯', '","parsed_steps":[', '已删除全部特征', '],"part":{', '"features":[]', '}}'];
    let preview = '';
    for (const d of deltas) preview = appendStreamPreview(preview, d);
    expect(preview).toBe('已清空零件实体与毛坯已删除全部特征');
    expect(preview).not.toMatch(/[{}[\]:,"\\]/);
  });
});
