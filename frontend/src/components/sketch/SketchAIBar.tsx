import React from 'react';
import { Loader2, Sparkles } from 'lucide-react';

interface SketchAIBarProps {
  open: boolean;
  setOpen: (v: boolean) => void;
  aiPrompt: string;
  setAiPrompt: (v: string) => void;
  aiLoading: boolean;
  aiNotice: { text: string; provider: string; actions?: string[] } | null;
  onRun: (overridePrompt?: string) => void;
}

const QUICK_CHIPS = [
  '加十字中心线并把当前选中/已有圆镜像对称',
  '围绕中心做 6 个 Ø8 分度圆 56 法兰圆形阵列并拉伸通孔',
  '外框向内偏移 10mm 画矩形并拉伸切除深 8 R4',
  '四角 2×2 矩形阵列 Ø10 通孔（间距 60×44）',
];

/** 2D 草图底部可折叠 AI 全能草图联动条。 */
export const SketchAIBar: React.FC<SketchAIBarProps> = ({
  open,
  setOpen,
  aiPrompt,
  setAiPrompt,
  aiLoading,
  aiNotice,
  onRun,
}) => {
  if (!open) {
    return (
      <button
        type="button"
        onClick={() => setOpen(true)}
        className="absolute bottom-3 left-3 z-30 h-7 px-2.5 rounded-md bg-[#181b20]/95 border border-[#303744] shadow-xl text-[11px] text-blue-200 flex items-center gap-1 hover:bg-[#232a36]"
      >
        <Sparkles className="w-3.5 h-3.5 text-blue-400" />
        AI 草图助手（点击展开）
      </button>
    );
  }
  return (
    <div className="absolute bottom-3 left-1/2 -translate-x-1/2 w-[min(740px,calc(100%-24px))] bg-[#181b20]/95 backdrop-blur-md border border-[#303744] rounded-md shadow-2xl p-2 space-y-1.5 text-slate-100">
      {aiNotice && (
        <div className="px-2 py-1 rounded bg-[#232934] border border-blue-500/30 text-[11px] text-blue-200 flex items-center justify-between gap-2">
          <span className="truncate" title={aiNotice.actions?.join('；')}>
            {aiNotice.text}
            {aiNotice.actions && aiNotice.actions.length > 0 ? `（已执行 ${aiNotice.actions.length} 步操作）` : ''}
          </span>
          <span className="num-mono text-[11px] text-slate-400 shrink-0">{aiNotice.provider}</span>
        </div>
      )}
      <div className="flex items-center gap-1.5">
        <Sparkles className="w-4 h-4 text-blue-400 shrink-0 ml-1" />
        <input
          type="text"
          value={aiPrompt}
          onChange={(e) => setAiPrompt(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === 'Enter') onRun();
          }}
          placeholder="用大白话指挥 AI 自动调用全套草图工具：镜像 / 圆形阵列 / 矩形阵列 / 偏移 / 直线 / 正六边形 / 拉伸切除..."
          className="flex-1 h-7 px-2 rounded bg-[#232830] border border-[#353d4a] text-[11.5px] text-white placeholder:text-slate-400 focus:border-blue-500 focus:outline-none"
        />
        <button
          type="button"
          disabled={aiLoading || !aiPrompt.trim()}
          onClick={() => onRun()}
          className="h-7 px-3 rounded bg-[#2563eb] hover:bg-blue-500 disabled:bg-slate-600 text-white text-[11px] font-medium inline-flex items-center gap-1 shrink-0"
        >
          {aiLoading ? <Loader2 className="w-3 h-3 animate-spin" /> : null}
          <span>AI 自动操作</span>
        </button>
      </div>
      <div className="flex flex-wrap items-center gap-1 text-[11px]">
        {QUICK_CHIPS.map((chip) => (
          <button
            key={chip}
            type="button"
            disabled={aiLoading}
            onClick={() => onRun(chip)}
            className="px-2 py-0.5 rounded bg-[#252b36] hover:bg-[#313a48] text-slate-300 transition-colors"
          >
            {chip}
          </button>
        ))}
      </div>
      <div className="flex justify-end">
        <button type="button" onClick={() => setOpen(false)} className="text-[11px] text-slate-400 hover:text-white">收起 ✕</button>
      </div>
    </div>
  );
};
