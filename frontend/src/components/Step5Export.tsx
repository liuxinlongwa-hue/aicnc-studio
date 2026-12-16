import React, { useState } from 'react';
import {
  ClipboardList,
  Download,
  FileCode2,
  Printer,
  RotateCw,
  ShieldAlert,
} from 'lucide-react';
import type { PlanResponse } from '../types/cnc';

interface Step5ExportProps {
  plan: PlanResponse | null;
  useArcs: boolean;
  useLineNumbers: boolean;
  useHsmSmoothing: boolean;
  includeFlipSetup: boolean;
  workRotationDeg: number;
  includeDryRunTrace: boolean;
  includeSoftJawFixture: boolean;
  onChangeUseArcs: (v: boolean) => void;
  onChangeUseLineNumbers: (v: boolean) => void;
  onChangeUseHsmSmoothing: (v: boolean) => void;
  onChangeIncludeFlipSetup: (v: boolean) => void;
  onChangeWorkRotationDeg: (v: number) => void;
  onChangeIncludeDryRunTrace: (v: boolean) => void;
  onChangeIncludeSoftJawFixture: (v: boolean) => void;
  onDownloadZip: () => Promise<void>;
}

export const Step5Export: React.FC<Step5ExportProps> = ({
  plan,
  useArcs,
  useLineNumbers,
  useHsmSmoothing,
  includeFlipSetup,
  workRotationDeg,
  includeDryRunTrace,
  includeSoftJawFixture,
  onChangeUseArcs,
  onChangeUseLineNumbers,
  onChangeUseHsmSmoothing,
  onChangeIncludeFlipSetup,
  onChangeWorkRotationDeg,
  onChangeIncludeDryRunTrace,
  onChangeIncludeSoftJawFixture,
  onDownloadZip,
}) => {
  const [activeFileIdx, setActiveFileIdx] = useState(0);
  const [downloading, setDownloading] = useState(false);

  if (!plan) {
    return <div className="text-xs text-slate-500 py-8 text-center">请先生成工艺方案</div>;
  }

  const files = plan.gcode_files;
  const safeIdx = Math.min(activeFileIdx, Math.max(0, files.length - 1));
  const activeFile = files[safeIdx];

  const downloadSingleFile = (filename: string, content: string) => {
    const blob = new Blob([content], { type: 'text/plain;charset=utf-8' });
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = filename;
    a.click();
    URL.revokeObjectURL(url);
  };

  const handleZip = async () => {
    setDownloading(true);
    try {
      await onDownloadZip();
    } finally {
      setDownloading(false);
    }
  };

  return (
    <div className="space-y-3">
      <div className="flex items-center justify-between">
        <div>
          <h2 className="text-xs font-semibold text-slate-900">后处理输出与装夹作业单</h2>
          <p className="text-[11px] text-slate-500 mt-0.5">
            目标控制器：{plan.machine.short_name}
          </p>
        </div>
        <span className="num-mono text-[10px] px-1.5 py-0.5 rounded bg-[#eef0f4] border border-[#d5dce6] text-slate-700">
          {files.length} 个 .nc
        </span>
      </div>

      {!plan.can_export && (
        <div className="rounded-md border border-red-200 bg-red-50 p-2.5 text-[11px] text-red-900 flex items-start gap-2">
          <ShieldAlert className="w-4 h-4 text-red-600 shrink-0 mt-0.5" />
          <span>当前方案存在安全拦截项，请返回步骤 3/4 修复后再导出上机。</span>
        </div>
      )}

      {/* 工业后处理与异形毛坯装夹辅助选项 */}
      <div className="rounded-md border border-[#d5dce6] bg-white p-2.5 space-y-2 text-xs">
        <div className="text-[11px] font-semibold text-slate-800">后处理与异形装夹辅助</div>
        <div className="space-y-1.5">
          <label className="flex items-center gap-2 cursor-pointer text-[11px] text-slate-700">
            <input type="checkbox" checked={useArcs} onChange={(e) => onChangeUseArcs(e.target.checked)} />
            <span>原生 G02/G03 圆弧插补压缩（走圆丝滑无顿挫）</span>
          </label>

          <label className="flex items-center gap-2 cursor-pointer text-[11px] text-slate-700">
            <input
              type="checkbox"
              checked={includeDryRunTrace}
              onChange={(e) => onChangeIncludeDryRunTrace(e.target.checked)}
            />
            <span>生成空走描边核对程序（00_DRYRUN_TRACE · Z+5mm 防跑偏）</span>
          </label>

          <label className="flex items-center gap-2 cursor-pointer text-[11px] text-slate-700">
            <input
              type="checkbox"
              checked={includeSoftJawFixture}
              onChange={(e) => onChangeIncludeSoftJawFixture(e.target.checked)}
            />
            <span>生成铝软爪仿形凹槽程序（98_FIXTURE_SOFTJAW · 夹歪异形件专用）</span>
          </label>

          <label className="flex items-center gap-2 cursor-pointer text-[11px] text-slate-700">
            <input
              type="checkbox"
              checked={includeFlipSetup}
              onChange={(e) => onChangeIncludeFlipSetup(e.target.checked)}
            />
            <span>生成第二序翻面程序（99_OP2_FLIP 飞平底面余量）</span>
          </label>

          {plan.machine.controller !== 'fluidnc' && (
            <>
              <label
                className="flex items-start gap-2 cursor-pointer text-[11px] text-slate-700"
                title="仅三菱 M70/M80 支持 G05.1 Q1 高速高精度前瞻平滑，可大幅减少曲线与圆角震纹；老款 M60 若报错请取消勾选"
              >
                <input
                  type="checkbox"
                  checked={useHsmSmoothing}
                  onChange={(e) => onChangeUseHsmSmoothing(e.target.checked)}
                  className="mt-0.5"
                />
                <span>
                  三菱 M70/M80 高速前瞻平滑控制（<span className="num-mono font-semibold">G05.1 Q1/Q0</span>，老款 M60 建议关闭）
                </span>
              </label>
              <label className="flex items-center gap-2 cursor-pointer text-[11px] text-slate-700">
                <input
                  type="checkbox"
                  checked={useLineNumbers}
                  onChange={(e) => onChangeUseLineNumbers(e.target.checked)}
                />
                <span>输出三菱 M60/M70 顺序行号（N10 N20 ...）</span>
              </label>
            </>
          )}
        </div>

        {/* 异形毛坯摆歪角度自动补偿（三菱 G68 / FluidNC 坐标预旋转） */}
        <div className="pt-2 border-t border-slate-100 flex items-center justify-between gap-2">
          <div className="min-w-0">
            <div className="text-[11px] font-medium text-slate-800 flex items-center gap-1">
              <RotateCw className="w-3 h-3 text-[#2563eb]" />
              工件装夹偏角补偿 (°)
            </div>
            <div className="text-[10px] text-slate-500">
              {plan.machine.controller === 'fluidnc'
                ? 'FluidNC 自动预旋转全部刀路坐标'
                : '三菱自动插入 G68 X0. Y0. R 坐标系旋转'}
            </div>
          </div>
          <input
            type="number"
            step="0.1"
            min={-180}
            max={180}
            value={workRotationDeg}
            onChange={(e) => onChangeWorkRotationDeg(Number(e.target.value) || 0)}
            className="w-20 h-7 px-2 rounded border border-[#cfd7e3] num-mono text-xs text-right"
          />
        </div>
      </div>

      {/* 一键打包导出 */}
      <button
        type="button"
        disabled={!plan.can_export || downloading}
        onClick={handleZip}
        className="w-full h-9 rounded-md bg-[#2563eb] hover:bg-[#1d4ed8] disabled:bg-slate-300 text-white text-xs font-semibold flex items-center justify-center gap-2 shadow-sm transition-colors"
      >
        <Download className="w-4 h-4" />
        <span>
          {downloading
            ? '正在打包...'
            : `打包下载全部 ${files.length} 个 .nc 程序 + 装夹作业单 (ZIP)`}
        </span>
      </button>

      {/* 上机装夹与对刀作业单 */}
      <div className="rounded-md border border-[#d5dce6] bg-white p-2.5 space-y-2">
        <div className="flex items-center justify-between">
          <span className="text-[11px] font-semibold text-slate-900 flex items-center gap-1.5">
            <ClipboardList className="w-3.5 h-3.5 text-[#2563eb]" />
            上机装夹与对刀作业单
          </span>
          <button
            type="button"
            onClick={() => window.print()}
            className="inline-flex items-center gap-1 text-[11px] text-slate-600 hover:text-slate-900"
          >
            <Printer className="w-3 h-3" />
            打印
          </button>
        </div>

        <div className="grid grid-cols-2 gap-1.5 text-[11px] bg-[#f7f8fa] rounded p-2 border border-[#e5e9f0]">
          <div>
            <span className="text-slate-400">毛坯：</span>
            <span className="num-mono text-slate-800">{plan.setup_sheet.stock_size_text}</span>
          </div>
          <div>
            <span className="text-slate-400">材料：</span>
            <span className="font-medium text-slate-800">{plan.setup_sheet.material_name}</span>
          </div>
          <div className="col-span-2">
            <span className="text-slate-400">原点：</span>
            <span className="font-medium text-blue-800">{plan.setup_sheet.origin_desc}</span>
          </div>
          <div className="col-span-2">
            <span className="text-slate-400">换刀：</span>
            <span className="text-slate-700">{plan.setup_sheet.tool_change_mode_desc}</span>
          </div>
        </div>

        <div className="space-y-1">
          <div className="text-[10.5px] font-semibold text-slate-600">按顺序装刀清单</div>
          {plan.setup_sheet.tool_sequence.map((t) => (
            <div
              key={t.step}
              className="flex items-center justify-between text-[11px] px-2 py-1 rounded bg-[#f7f8fa] border border-[#e5e9f0]"
            >
              <div className="min-w-0">
                <span className="num-mono font-bold text-slate-900 mr-1.5">
                  {t.step}. {t.tool_number}
                </span>
                <span className="text-slate-700">{t.tool_name}</span>
              </div>
              <span className="num-mono text-[10px] text-slate-500 shrink-0 ml-2">S{t.rpm}</span>
            </div>
          ))}
        </div>

        <ul className="space-y-1 text-[10.5px] text-slate-600 list-disc pl-4">
          {plan.setup_sheet.operator_reminders.map((r, i) => (
            <li key={i}>{r}</li>
          ))}
        </ul>
      </div>

      {/* G 代码文件标签预览 */}
      {files.length > 0 && activeFile && (
        <div className="rounded-md border border-[#d5dce6] bg-white overflow-hidden">
          <div className="px-2.5 py-1.5 bg-[#eef0f4] border-b border-[#d5dce6] flex items-center justify-between">
            <span className="text-[11px] font-semibold text-slate-800 flex items-center gap-1.5">
              <FileCode2 className="w-3.5 h-3.5 text-slate-500" />
              G 代码预览
            </span>
            <button
              type="button"
              onClick={() => downloadSingleFile(activeFile.filename, activeFile.content)}
              className="text-[11px] font-medium text-[#2563eb] hover:underline"
            >
              单独下载
            </button>
          </div>

          <div className="flex gap-1 p-1 bg-[#f7f8fa] overflow-x-auto border-b border-[#e5e9f0]">
            {files.map((gf, idx) => (
              <button
                key={gf.filename}
                type="button"
                onClick={() => setActiveFileIdx(idx)}
                className={`px-2 py-0.5 rounded text-[10.5px] num-mono whitespace-nowrap transition-colors ${
                  idx === safeIdx
                    ? 'bg-[#181b20] text-white font-medium'
                    : 'text-slate-600 hover:bg-slate-200/70'
                }`}
              >
                {gf.filename}
              </button>
            ))}
          </div>

          <div className="px-2.5 py-1 bg-[#fafbfd] text-[10.5px] text-slate-500 border-b border-slate-100 flex justify-between">
            <span className="truncate">{activeFile.operations_summary}</span>
            <span className="num-mono shrink-0 ml-2">{activeFile.line_count} 行</span>
          </div>

          <pre className="p-2.5 bg-[#12151a] text-slate-100 num-mono text-[10.5px] leading-relaxed max-h-56 overflow-auto">
            {activeFile.content}
          </pre>
        </div>
      )}
    </div>
  );
};
