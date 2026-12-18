import React, { useMemo, useState } from 'react';

interface GCodePreviewProps {
  content: string;
}

const ROW_H = 16;
const VIEW_H = 340;

type Kind = 'comment' | 'rapid' | 'cut' | 'arc' | 'tool' | 'program' | 'other';

const KIND_CLASS: Record<Kind, string> = {
  comment: 'text-slate-500 italic',
  rapid: 'text-red-300',
  cut: 'text-slate-100',
  arc: 'text-cyan-300',
  tool: 'text-amber-300',
  program: 'text-emerald-300 font-semibold',
  other: 'text-slate-300',
};

const KIND_LABEL: Record<Kind, string> = {
  comment: '注释',
  rapid: 'G00 快移',
  cut: 'G01 切削',
  arc: 'G02/G03 圆弧',
  tool: 'T/M 换刀·主轴',
  program: '程序号',
  other: '其他',
};

export function classifyGCodeLine(line: string): Kind {
  const t = line.trim();
  if (!t) return 'other';
  if (t.startsWith('(') || t.startsWith(';')) return 'comment';
  if (t.startsWith('%') || /^[Oo]\d/.test(t)) return 'program';
  if (/\b[Gg]0?0\b/.test(t)) return 'rapid';
  if (/\b[Gg]0?[23]\b/.test(t)) return 'arc';
  if (/\b[Tt]\d|\b[Mm]0?6\b|\b[Mm]0?[358]\b|\b[Mm]30\b|\b[Ss]\d/.test(t)) return 'tool';
  if (/\b[Gg]0?1\b/.test(t)) return 'cut';
  return 'other';
}

interface PreviewLine {
  no: number;
  text: string;
  kind: Kind;
}

export const GCodePreview: React.FC<GCodePreviewProps> = ({ content }) => {
  const allLines = useMemo(() => content.split(/\r?\n/), [content]);
  const [scrollTop, setScrollTop] = useState(0);
  const [onlyKey, setOnlyKey] = useState(false);

  const items = useMemo<PreviewLine[]>(() => {
    const arr: PreviewLine[] = [];
    allLines.forEach((text, i) => {
      const kind = classifyGCodeLine(text);
      if (onlyKey && (kind === 'cut' || kind === 'other')) return;
      arr.push({ no: i + 1, text, kind });
    });
    return arr;
  }, [allLines, onlyKey]);

  const total = items.length;
  const start = Math.max(0, Math.floor(scrollTop / ROW_H) - 4);
  const slice = items.slice(start, start + Math.ceil(VIEW_H / ROW_H) + 10);
  const totalHeight = total * ROW_H;

  return (
    <div className="bg-[#12151a]">
      <div className="flex flex-wrap items-center gap-2 px-2.5 py-1.5 border-b border-slate-700/70 text-[10px] text-slate-400">
        {(Object.keys(KIND_LABEL) as Kind[]).filter((k) => k !== 'other').map((k) => (
          <span key={k} className={`inline-flex items-center gap-1 ${KIND_CLASS[k]}`}>
            <span className="inline-block w-1.5 h-1.5 rounded-full bg-current" />
            {KIND_LABEL[k]}
          </span>
        ))}
        <label className="ml-auto inline-flex items-center gap-1 cursor-pointer text-slate-300">
          <input
            type="checkbox"
            checked={onlyKey}
            onChange={(e) => {
              setOnlyKey(e.target.checked);
              setScrollTop(0);
            }}
            className="w-3 h-3 accent-blue-500"
          />
          只看关键行
        </label>
      </div>
      <div
        onScroll={(e) => setScrollTop(e.currentTarget.scrollTop)}
        className="overflow-auto num-mono text-[10.5px] leading-none"
        style={{ height: VIEW_H }}
      >
        <div style={{ position: 'relative', height: totalHeight, minWidth: 'max-content' }}>
          {slice.map((it, idx) => (
            <div
              key={it.no}
              style={{ position: 'absolute', top: (start + idx) * ROW_H, height: ROW_H, whiteSpace: 'pre' }}
              className="flex items-center pr-3"
            >
              <span className="w-12 shrink-0 text-right pr-2 text-[10px] text-slate-500 select-none">
                {it.no}
              </span>
              <span className={KIND_CLASS[it.kind]}>{it.text}</span>
            </div>
          ))}
        </div>
      </div>
      <div className="px-2.5 py-1 border-t border-slate-700/70 text-[10px] text-slate-500 flex justify-between">
        <span>行号 + 语法高亮（G00 红 / G01 白 / G02-G03 青 / T·M 琥珀）</span>
        <span>共 {allLines.length} 行 · 当前显示 {total} 行</span>
      </div>
    </div>
  );
};
