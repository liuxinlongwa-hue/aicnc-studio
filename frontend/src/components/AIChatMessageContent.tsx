import React from 'react';
import { Loader2 } from 'lucide-react';

export interface AIChatMessageContentProps {
  text: string;
  selfCheck?: string[];
  detail?: string[];
  detailExpanded?: boolean;
}

/**
 * AI 对话卡片正文：summary / 自检 / 展开明细必须是纵向块级排布。
 * 之前这三块是同一个 flex 行里的兄弟节点，summary 和「自检通过」会挤在同一行互相压字。
 * 文案容器统一 min-w-0 + break-words，长文本（含中文/连续英文）都能正常折行。
 */
export const AIChatMessageContent: React.FC<AIChatMessageContentProps> = ({
  text,
  selfCheck,
  detail,
  detailExpanded = false,
}) => (
  <div data-testid="ai-chat-message-content" className="min-w-0 flex-1 flex flex-col gap-1">
    <div
      data-testid="ai-chat-message-text"
      className="text-slate-800 font-medium leading-relaxed break-words whitespace-pre-wrap"
    >
      {text}
    </div>
    {selfCheck &&
      (selfCheck.length > 0 ? (
        <div
          data-testid="ai-chat-message-self-check"
          className="rounded border border-amber-200 bg-amber-50 px-1.5 py-1 text-[10.5px] leading-snug text-amber-900 break-words whitespace-pre-wrap"
        >
          ⚠ 自检：{selfCheck.join(' · ')}
        </div>
      ) : (
        <div
          data-testid="ai-chat-message-self-check"
          className="text-[10px] leading-snug text-emerald-700 break-words"
        >
          🔍 自检通过（数量 / 孔位 / 尺寸与要求一致）
        </div>
      ))}
    {detailExpanded && detail && detail.length > 0 && (
      <div
        data-testid="ai-chat-message-detail"
        className="pt-1 space-y-0.5 text-[11px] text-slate-500 border-t border-slate-100"
      >
        {detail.map((d, dIdx) => (
          <div key={dIdx} className="break-words whitespace-pre-wrap">
            · {d}
          </div>
        ))}
      </div>
    )}
  </div>
);

export interface AIStreamStatusProps {
  streamPreview?: string;
}

/**
 * AI 流式推理状态行：状态文案和流式预览纵向排布（不再同一 flex 行左右对挤），
 * 预览不截断（无 truncate / whitespace-nowrap），长文本换行显示。
 */
export const AIStreamStatus: React.FC<AIStreamStatusProps> = ({ streamPreview }) => (
  <div
    data-testid="ai-stream-status"
    role="status"
    aria-live="polite"
    className="flex items-start gap-2 px-2.5 py-1.5 text-xs text-[#2563eb] font-medium"
  >
    <Loader2 className="w-4 h-4 animate-spin shrink-0 mt-0.5" />
    <div data-testid="ai-stream-body" className="min-w-0 flex-1 flex flex-col gap-0.5">
      <div data-testid="ai-stream-status-text" className="leading-relaxed break-words">
        AI 正在理解并直接更新 3D 模型...
      </div>
      {streamPreview && (
        <div
          data-testid="ai-stream-preview"
          className="text-[10px] leading-snug text-slate-500 break-words whitespace-pre-wrap"
          title={streamPreview}
        >
          {streamPreview}
        </div>
      )}
    </div>
  </div>
);
