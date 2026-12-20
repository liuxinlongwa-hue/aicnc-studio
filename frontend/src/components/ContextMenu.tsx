import React, { useEffect, useRef } from 'react';

export interface ContextMenuItem {
  id: string;
  label: string;
  shortcut?: string;
  icon?: React.ReactNode;
  danger?: boolean;
  disabled?: boolean;
  dividerBefore?: boolean;
  onClick: () => void;
}

export interface ContextMenuState {
  x: number;
  y: number;
  title?: string;
  items: ContextMenuItem[];
}

interface ContextMenuProps {
  menu: ContextMenuState | null;
  onClose: () => void;
}

export const ContextMenu: React.FC<ContextMenuProps> = ({ menu, onClose }) => {
  const ref = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    if (!menu) return;
    const onDown = (e: MouseEvent) => {
      if (ref.current && !ref.current.contains(e.target as Node)) {
        onClose();
      }
    };
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') onClose();
    };
    const onBlur = () => onClose();
    window.addEventListener('mousedown', onDown, true);
    window.addEventListener('keydown', onKey);
    window.addEventListener('blur', onBlur);
    return () => {
      window.removeEventListener('mousedown', onDown, true);
      window.removeEventListener('keydown', onKey);
      window.removeEventListener('blur', onBlur);
    };
  }, [menu, onClose]);

  if (!menu) return null;

  const menuW = 240;
  const estH = (menu.title ? 28 : 0) + menu.items.length * 30 + 16;
  const left = Math.max(8, Math.min(window.innerWidth - menuW - 8, menu.x));
  const top = Math.max(8, Math.min(window.innerHeight - estH - 8, menu.y));

  return (
    <div
      ref={ref}
      style={{ left, top, width: menuW }}
      onContextMenu={(e) => e.preventDefault()}
      className="fixed z-50 rounded-md border border-[#2f3642] bg-[#1b1f26]/95 backdrop-blur-md text-slate-100 shadow-2xl py-1 select-none text-[11.5px]"
    >
      {menu.title && (
        <div className="px-2.5 py-1 text-[11px] font-semibold text-slate-400 border-b border-[#2c3340] truncate">
          {menu.title}
        </div>
      )}
      {menu.items.map((item) => (
        <React.Fragment key={item.id}>
          {item.dividerBefore && <div className="my-1 border-t border-[#2c3340]" />}
          <button
            type="button"
            disabled={item.disabled}
            onClick={() => {
              if (item.disabled) return;
              onClose();
              item.onClick();
            }}
            className={`w-full px-2.5 py-1.5 flex items-center justify-between gap-2 text-left transition-colors disabled:opacity-35 ${
              item.danger
                ? 'text-red-400 hover:bg-red-500/20 hover:text-red-300'
                : 'text-slate-200 hover:bg-[#2563eb] hover:text-white'
            }`}
          >
            <span className="inline-flex items-center gap-2 min-w-0">
              {item.icon && <span className="shrink-0 opacity-85">{item.icon}</span>}
              <span className="truncate">{item.label}</span>
            </span>
            {item.shortcut && (
              <span className="text-[11px] font-mono opacity-60 shrink-0">{item.shortcut}</span>
            )}
          </button>
        </React.Fragment>
      ))}
    </div>
  );
};
