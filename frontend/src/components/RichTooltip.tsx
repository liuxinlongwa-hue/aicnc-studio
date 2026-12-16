import React, { useEffect, useId, useRef, useState } from 'react';
import { HelpCircle } from 'lucide-react';
import { GLOSSARY, type GlossaryEntry } from '../data/glossary';

interface RichTooltipProps {
  glossaryKey?: string;
  entry?: GlossaryEntry;
  label?: string;
  children?: React.ReactNode;
}

function DiagramSvg({ kind }: { kind?: GlossaryEntry['diagram'] }) {
  if (!kind) return null;
  if (kind === 'step_down') {
    return (
      <svg viewBox="0 0 220 68" className="w-full h-16 rounded bg-slate-50 border border-slate-200 my-2">
        <rect x="14" y="28" width="192" height="32" fill="#cbd5e1" stroke="#64748b" strokeWidth="1" />
        <rect x="64" y="28" width="92" height="14" fill="#eef2ff" stroke="#1d4ed8" strokeDasharray="3 2" />
        <rect x="98" y="6" width="16" height="36" rx="2" fill="#334155" />
        <line x1="170" y1="28" x2="170" y2="42" stroke="#dc2626" strokeWidth="1.5" />
        <text x="175" y="39" fontSize="9.5" fill="#dc2626" fontWeight="600">ap 切深</text>
        <text x="18" y="22" fontSize="9" fill="#475569">铣刀分层下切</text>
      </svg>
    );
  }
  if (kind === 'corner_r') {
    return (
      <svg viewBox="0 0 220 68" className="w-full h-16 rounded bg-slate-50 border border-slate-200 my-2">
        <path d="M 30 56 L 30 22 Q 30 12 40 12 L 105 12" fill="none" stroke="#1e293b" strokeWidth="2" />
        <circle cx="44" cy="26" r="13" fill="#dbeafe" stroke="#1d4ed8" strokeWidth="1.5" />
        <line x1="44" y1="26" x2="34" y2="17" stroke="#dc2626" strokeWidth="1.3" />
        <text x="64" y="30" fontSize="9.5" fill="#1d4ed8" fontWeight="600">刀具半径 ≤ R角</text>
        <text x="64" y="45" fontSize="9" fill="#475569">R角越大，刀越粗越稳</text>
      </svg>
    );
  }
  if (kind === 'helical_bore') {
    return (
      <svg viewBox="0 0 220 68" className="w-full h-16 rounded bg-slate-50 border border-slate-200 my-2">
        <rect x="20" y="14" width="60" height="44" fill="#e2e8f0" stroke="#64748b" />
        <rect x="34" y="14" width="32" height="44" fill="#ffffff" stroke="#94a3b8" />
        <path d="M 42 16 C 58 20, 42 26, 58 30 C 42 34, 58 40, 42 44 C 58 48, 42 54, 58 56" fill="none" stroke="#16a34a" strokeWidth="1.8" />
        <text x="90" y="28" fontSize="9.5" fill="#15803d" fontWeight="600">螺旋下刀铣大孔</text>
        <text x="90" y="43" fontSize="9" fill="#475569">不用换对应大钻头</text>
        <text x="90" y="55" fontSize="9" fill="#475569">排屑顺畅、圆度更高</text>
      </svg>
    );
  }
  if (kind === 'origin_g54') {
    return (
      <svg viewBox="0 0 220 68" className="w-full h-16 rounded bg-slate-50 border border-slate-200 my-2">
        <rect x="32" y="18" width="110" height="36" fill="#cbd5e1" stroke="#475569" strokeWidth="1.2" />
        <circle cx="32" cy="54" r="5" fill="#1d4ed8" />
        <line x1="32" y1="54" x2="72" y2="54" stroke="#dc2626" strokeWidth="1.6" />
        <line x1="32" y1="54" x2="32" y2="26" stroke="#16a34a" strokeWidth="1.6" />
        <text x="76" y="58" fontSize="9" fill="#dc2626" fontWeight="600">X+</text>
        <text x="20" y="25" fontSize="9" fill="#16a34a" fontWeight="600">Y+</text>
        <text x="150" y="34" fontSize="9.5" fill="#1d4ed8" fontWeight="600">G54 原点</text>
        <text x="150" y="48" fontSize="9" fill="#475569">上机对刀清零处</text>
      </svg>
    );
  }
  if (kind === 'tool_change') {
    return (
      <svg viewBox="0 0 220 68" className="w-full h-16 rounded bg-slate-50 border border-slate-200 my-2">
        <rect x="12" y="16" width="56" height="36" rx="4" fill="#eff6ff" stroke="#1d4ed8" />
        <text x="19" y="33" fontSize="9" fill="#1d4ed8" fontWeight="600">01_T01.nc</text>
        <text x="22" y="45" fontSize="8" fill="#475569">对Z0→加工</text>
        <text x="74" y="37" fontSize="12" fill="#64748b">→</text>
        <rect x="88" y="16" width="56" height="36" rx="4" fill="#eff6ff" stroke="#1d4ed8" />
        <text x="95" y="33" fontSize="9" fill="#1d4ed8" fontWeight="600">02_T02.nc</text>
        <text x="96" y="45" fontSize="8" fill="#475569">换刀重对Z0</text>
        <text x="150" y="37" fontSize="12" fill="#64748b">→</text>
        <rect x="164" y="16" width="46" height="36" rx="4" fill="#f0fdf4" stroke="#16a34a" />
        <text x="172" y="37" fontSize="9" fill="#15803d" fontWeight="600">防撞刀</text>
      </svg>
    );
  }
  if (kind === 'stock_margin') {
    return (
      <svg viewBox="0 0 220 68" className="w-full h-16 rounded bg-slate-50 border border-slate-200 my-2">
        <rect x="26" y="12" width="120" height="44" fill="#e2e8f0" stroke="#64748b" strokeDasharray="4 2" />
        <rect x="36" y="22" width="100" height="30" fill="#94a3b8" stroke="#1e293b" />
        <line x1="152" y1="12" x2="152" y2="22" stroke="#d97706" strokeWidth="1.5" />
        <text x="157" y="20" fontSize="9" fill="#b45309" fontWeight="600">顶面飞面余量</text>
        <text x="64" y="41" fontSize="9" fill="#ffffff" fontWeight="600">成品工件</text>
      </svg>
    );
  }
  return (
    <svg viewBox="0 0 220 68" className="w-full h-16 rounded bg-slate-50 border border-slate-200 my-2">
      <rect x="18" y="38" width="184" height="22" fill="#cbd5e1" stroke="#475569" />
      <path d="M 45 48 L 45 14 L 165 14 L 165 48" fill="none" stroke="#dc2626" strokeWidth="1.8" strokeDasharray="4 2" />
      <text x="72" y="11" fontSize="9" fill="#dc2626" fontWeight="600">安全高度 Safe Z 以上才快移</text>
    </svg>
  );
}

/**
 * 遵循 WCAG 1.4.13（可悬停、可按 Esc 关闭、鼠标移至卡片内保持不消失）的新手图文提示组件。
 */
export const RichTooltip: React.FC<RichTooltipProps> = ({ glossaryKey, entry, label, children }) => {
  const data = entry ?? (glossaryKey ? GLOSSARY[glossaryKey] : undefined);
  const [open, setOpen] = useState(false);
  const [pos, setPos] = useState<{ top: number; left: number }>({ top: 0, left: 0 });
  const triggerRef = useRef<HTMLButtonElement | null>(null);
  const openTimer = useRef<number | null>(null);
  const closeTimer = useRef<number | null>(null);
  const tipId = useId();

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') setOpen(false);
    };
    if (open) {
      window.addEventListener('keydown', onKey);
    }
    return () => window.removeEventListener('keydown', onKey);
  }, [open]);

  if (!data) {
    return <>{children}</>;
  }

  const computePos = () => {
    const el = triggerRef.current;
    if (!el) return;
    const rect = el.getBoundingClientRect();
    const cardW = 288;
    const cardH = 220;
    let left = rect.left - cardW / 2 + rect.width / 2;
    left = Math.max(12, Math.min(window.innerWidth - cardW - 12, left));
    let top = rect.bottom + 8;
    if (top + cardH > window.innerHeight - 12) {
      top = Math.max(12, rect.top - cardH - 8);
    }
    setPos({ top, left });
  };

  const scheduleOpen = () => {
    if (closeTimer.current) window.clearTimeout(closeTimer.current);
    openTimer.current = window.setTimeout(() => {
      computePos();
      setOpen(true);
    }, 220);
  };

  const scheduleClose = () => {
    if (openTimer.current) window.clearTimeout(openTimer.current);
    closeTimer.current = window.setTimeout(() => setOpen(false), 160);
  };

  const keepOpen = () => {
    if (closeTimer.current) window.clearTimeout(closeTimer.current);
  };

  return (
    <span className="inline-flex items-center gap-1 align-middle">
      {children}
      <button
        ref={triggerRef}
        type="button"
        aria-label={`了解 ${label || data.title}`}
        aria-describedby={open ? tipId : undefined}
        aria-expanded={open}
        onMouseEnter={scheduleOpen}
        onMouseLeave={scheduleClose}
        onFocus={() => {
          computePos();
          setOpen(true);
        }}
        onBlur={scheduleClose}
        onClick={(e) => {
          e.stopPropagation();
          computePos();
          setOpen(true);
        }}
        className="inline-flex items-center justify-center w-4 h-4 rounded-full text-slate-400 hover:text-blue-700 hover:bg-blue-50 focus:outline-none focus:ring-2 focus:ring-blue-500/40 transition-colors"
      >
        <HelpCircle className="w-3.5 h-3.5" />
      </button>

      {open && (
        <div
          id={tipId}
          role="tooltip"
          onMouseEnter={keepOpen}
          onMouseLeave={scheduleClose}
          style={{ top: pos.top, left: pos.left }}
          className="fixed z-50 w-72 rounded-lg border border-slate-200 bg-white p-3.5 shadow-xl text-left text-xs leading-relaxed text-slate-700"
        >
          <div className="font-semibold text-slate-900 text-[13px] mb-1">{data.title}</div>
          <p className="text-slate-600">{data.plain}</p>
          <DiagramSvg kind={data.diagram} />
          {data.effectUp && (
            <div className="mt-1.5 text-[11px] text-slate-600">
              <span className="font-semibold text-amber-700">· </span>
              {data.effectUp}
            </div>
          )}
          {data.effectDown && (
            <div className="mt-1 text-[11px] text-slate-600">
              <span className="font-semibold text-slate-700">· </span>
              {data.effectDown}
            </div>
          )}
          {data.recommend && (
            <div className="mt-2 rounded bg-blue-50 border border-blue-100 px-2 py-1.5 text-[11px] text-blue-900">
              <span className="font-semibold">推荐：</span>
              {data.recommend}
            </div>
          )}
        </div>
      )}
    </span>
  );
};
