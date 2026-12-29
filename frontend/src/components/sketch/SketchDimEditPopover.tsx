import React from 'react';
import { Ruler } from 'lucide-react';

interface SketchDimEditPopoverProps {
  title: string;
  draft: string;
  setDraft: (v: string) => void;
  onSubmit: () => void;
  onDelete: () => void;
  onCancel: () => void;
}

/** 2D 草图尺寸标注数值内联编辑浮窗（确认后实时同步草图 + 3D + 刀路）。 */
export const SketchDimEditPopover: React.FC<SketchDimEditPopoverProps> = ({
  title,
  draft,
  setDraft,
  onSubmit,
  onDelete,
  onCancel,
}) => (
  <form
    onSubmit={(e) => {
      e.preventDefault();
      onSubmit();
    }}
    className="absolute top-12 left-1/2 -translate-x-1/2 z-40 w-max max-w-[calc(100%-24px)] flex items-center gap-2 px-3 py-2 rounded-lg bg-[#181b20] text-white border border-blue-500/60 shadow-2xl text-xs"
  >
    <Ruler className="w-3.5 h-3.5 text-sky-400 shrink-0" />
    <span className="text-[11px] text-slate-300 max-w-[180px] min-w-0 truncate">{title}</span>
    <input
      type="number"
      step="0.1"
      min="0.5"
      autoFocus
      value={draft}
      onChange={(e) => setDraft(e.target.value)}
      onFocus={(e) => e.target.select()}
      className="w-24 shrink-0 h-7 px-2 rounded bg-white text-slate-900 num-mono font-semibold text-xs focus:outline-none focus:ring-2 focus:ring-blue-400"
    />
    <span className="text-[11px] text-slate-400 shrink-0 whitespace-nowrap">mm</span>
    <button
      type="submit"
      className="h-7 px-2.5 shrink-0 whitespace-nowrap rounded bg-[#2563eb] hover:bg-[#1d4ed8] text-white text-[11px] font-medium"
    >
      确定同步
    </button>
    <button
      type="button"
      onClick={onDelete}
      className="h-7 px-2 shrink-0 whitespace-nowrap rounded bg-red-500/20 hover:bg-red-500/35 text-red-200 text-[11px]"
      title="移除这条尺寸标注"
    >
      删标注
    </button>
    <button
      type="button"
      onClick={onCancel}
      className="h-7 px-2 shrink-0 whitespace-nowrap rounded hover:bg-slate-700 text-slate-300 text-[11px]"
    >
      取消
    </button>
  </form>
);
