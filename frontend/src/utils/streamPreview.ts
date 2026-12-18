/**
 * AI 建模流式 delta 的显示过滤。
 *
 * 后端 /api/ai/build-from-prompt/stream 在 json_object 模式下逐 token 吐出的是
 * 原始 JSON 文本（如截图里的 `titles":[],"datum_planes":[],"features":...`）。
 * 这些 delta 只能说明「模型还在生成」，绝不能原样拼进聊天/状态文本。
 * 这里只放行像中文总结的人话片段，其余（JSON 结构符 / key / 纯 ASCII token）一律丢弃。
 */

// JSON 语法符号：出现任何一个就按原始 JSON 片段处理（引号、冒号、括号、逗号、反斜杠）。
const JSON_SYNTAX_RE = /[{}[\]:,"\\]/;
// 至少有一个汉字才当作人话；`summary` / `datum_planes` 这类纯 ASCII token 不放行。
const CJK_RE = /[\u3400-\u9fff]/;

/** 过滤单个流式 delta：是友好人话则返回规范化文本，否则返回空串（不显示）。 */
export function displayableStreamDelta(delta: string): string {
  const raw = (delta ?? '').trim();
  if (!raw) return '';
  if (JSON_SYNTAX_RE.test(raw)) return '';
  if (!CJK_RE.test(raw)) return '';
  // 折叠空白，避免状态行被换行/连续空格撑开。
  return raw.replace(/\s+/g, ' ');
}

/** 把通过过滤的 delta 追加到状态预览，只保留最近 maxLen 个字符。 */
export function appendStreamPreview(prev: string, delta: string, maxLen = 90): string {
  const piece = displayableStreamDelta(delta);
  if (!piece) return prev;
  return (prev + piece).slice(-maxLen);
}
