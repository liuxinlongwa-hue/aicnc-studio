import React, { useState } from 'react';
import {
  ClipboardList,
  Download,
  FileCode2,
  Printer,
  RotateCw,
  ShieldAlert,
} from 'lucide-react';
import { GCodePreview } from './GCodePreview';
import type { CustomGCode, PlanResponse, PostConfig, ToolChangeMode } from '../types/cnc';

export const DEFAULT_POST_CONFIG: PostConfig = {
  safe_retract_mode: 'g28_g91',
  end_park_mode: 'g28_y0',
  pre_stage_next_tool: false,
  emit_m01_optional_stop: false,
  xy_before_g43: true,
  native_helical_arcs: true,
  arc_format: 'ij',
  coord_decimals: 3,
  line_ending: 'lf',
  include_summary_header: true,
};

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
  onPrintSetupSheet?: () => Promise<void>;
  postConfig?: PostConfig;
  onChangePostConfig?: (v: PostConfig) => void;
  customGcode?: CustomGCode;
  onChangeCustomGcode?: (v: CustomGCode) => void;
  toolChangeMode?: ToolChangeMode;
  onChangeToolChangeMode?: (v: ToolChangeMode) => void;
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
  onPrintSetupSheet,
  postConfig = DEFAULT_POST_CONFIG,
  onChangePostConfig,
  customGcode = {},
  onChangeCustomGcode,
  toolChangeMode,
  onChangeToolChangeMode,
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
        <span className="num-mono text-[11px] px-1.5 py-0.5 rounded bg-[#eef0f4] border border-[#d5dce6] text-slate-700">
          {files.length} 个 .nc
        </span>
      </div>

      {!plan.can_export && (
        <div className="rounded-md border border-red-200 bg-red-50 p-2.5 text-[11px] text-red-900 flex items-start gap-2">
          <ShieldAlert className="w-4 h-4 text-red-600 shrink-0 mt-0.5" />
          <span>当前方案存在安全拦截项，请返回步骤 3/4 修复后再导出上机。</span>
        </div>
      )}

      {/* 单文件 NC 快捷入口：换刀方式 split_by_tool 时提示可一键切到 manual_m00 */}
      {toolChangeMode === 'split_by_tool' && onChangeToolChangeMode && (
        <div className="rounded-md border border-indigo-200 bg-indigo-50 px-2.5 py-2 text-[11px] text-indigo-900 flex items-center justify-between gap-2">
          <span>
            想要 <b>一个 .nc 文件</b>（全部工序合在一个程序里、中间 M00 停刀换刀）？ 把「换刀方式」改成
            <b> 单文件中间自动抬刀 M00</b> 即可。
          </span>
          <button
            type="button"
            onClick={() => onChangeToolChangeMode('manual_m00')}
            className="shrink-0 px-2 py-1 rounded border border-indigo-300 bg-white hover:bg-indigo-100 font-medium"
          >
            改成单文件 NC
          </button>
        </div>
      )}
      {toolChangeMode === 'manual_m00' && (
        <div className="rounded-md border border-emerald-200 bg-emerald-50 px-2.5 py-2 text-[11px] text-emerald-900">
          当前是 <b>单文件 M00</b> 模式：全部工序在同一个 ALL_OPS.nc 里（换刀处 M00 暂停，按注释提示换刀并核对 Z0）。
          下方「空走描边 / 翻面程序」等勾选项若不需要可关掉，关掉后就只剩这一个 .nc。
        </div>
      )}
      <details className="rounded-md border border-sky-200 bg-sky-50/80 px-2.5 py-2 text-[11px] text-sky-900">
        <summary className="cursor-pointer font-semibold">📘 后处理白话说明（小白必读：这些 G 代码什么意思）</summary>
        <div className="mt-1.5 space-y-1 leading-relaxed">
          <div>
            程序头部 <b>G54</b>=用你设的工件零点，<b>G90</b>=绝对坐标，<b>G17</b>=XY 平面，
            <b>G40/G49</b>=取消旧刀补/刀长补，<b>G91 G28 Z0.</b>=Z 轴先回机械零点。
          </div>
          <div>
            <b>S</b>=主轴转速(rpm)，<b>F</b>=进给速度(mm/min)；<b>M03</b>=主轴正转，<b>M05</b>=停，
            <b>M08</b>=开冷却，<b>M30</b>=程序结束；<b>G00</b>=空走快移，<b>G01</b>=切削进给。
          </div>
          {plan.machine.has_atc ? (
            <div>
              你的机床带刀库 ATC：换刀由 <b>Txx M06</b> 自动执行，<b>G43 Hxx</b> 读取该刀刀长补——
              上机前务必在机床里对好每把刀的 H 号。
            </div>
          ) : (
            <div>
              你的机床无刀库：本方案按刀拆成 <b>{files.length}</b> 个 .nc 文件。每换一把刀只需重新对一次
              <b> Z0</b>（顶面），不需要懂 H 刀长补。
            </div>
          )}
          {plan.machine.controller === 'fluidnc' || plan.machine.controller === 'grbl' ? (
            <div>
              当前控制器为 {plan.machine.short_name}：已自动把固定循环 <b>G81/G83</b> 展开为逐段
              <b> G00/G01</b> 啄钻，并禁用不支持的 <b>G41/G43/M06</b>，照文件跑即可。
            </div>
          ) : (
            <div>
              当前控制器为 {plan.machine.short_name}：坐标强制带小数点，支持固定循环/刀补，
              换刀前请确认 <b>H 刀长补</b>与 <b>T 号</b>一一对应。
            </div>
          )}
          <div>
            {useArcs
              ? '已开启 G02/G03 圆弧插补：走圆更顺滑，程序更短。'
              : '已关闭圆弧插补：全部用 G01 直线逼近，程序更长但老控制器兼容性最好。'}
            {useHsmSmoothing
              ? plan.machine.controller === 'haas'
                ? ' 已开启 Haas 高速平滑（G187 P3 E0.02）：减少圆角震纹。'
                : ' 已开启高速前瞻平滑（G05.1 Q1）：减少圆角震纹。'
              : ''}
          </div>
          <div className="text-sky-800/80">
            上机 6 步：装夹 → 对刀/对 Z0 → 分中 → 传入 .nc（DNC/CF 卡/U盘）→ 空跑手放急停旁 →
            把进给倍率打到 30~50% 试切第一刀。
          </div>
        </div>
      </details>

      {/* 工业后处理与异形毛坯装夹辅助选项（默认折叠，让新手首屏聚焦下载与装夹单） */}
      <details className="rounded-md border border-[#d5dce6] bg-white p-2.5 text-xs">
        <summary className="cursor-pointer select-none text-[11px] font-semibold text-slate-800 flex items-center justify-between">
          <span>高级：后处理与异形装夹辅助（默认已按最优配置）</span>
          <span className="text-[11px] font-normal text-blue-600">展开设置</span>
        </summary>
        <div className="mt-2 space-y-2">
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

          {(plan.machine.controller === 'mitsubishi_m60_m70' || plan.machine.controller === 'mitsubishi_atc' || plan.machine.controller === 'fanuc' || plan.machine.controller === 'haas') && (
            <>
              <label
                className="flex items-start gap-2 cursor-pointer text-[11px] text-slate-700"
                title={plan.machine.controller === 'haas' ? 'Haas G187：P3 精加工档 + E0.02mm 轮廓公差，可减小圆角震纹；结尾用 G187 P1 恢复默认' : '三菱 M70/M80 与 FANUC 支持 G05.1 Q1 高速高精度前瞻平滑，可大幅减少曲线与圆角震纹；老款 M60 若报错请取消勾选'}
              >
                <input
                  type="checkbox"
                  checked={useHsmSmoothing}
                  onChange={(e) => onChangeUseHsmSmoothing(e.target.checked)}
                  className="mt-0.5"
                />
                <span>
                  {plan.machine.controller === 'haas' ? (
                    <>Haas 高速高光平滑（<span className="num-mono font-semibold">G187 P3 E0.02</span>，结尾 G187 P1 恢复）</>
                  ) : (
                    <>三菱 M70/M80 · FANUC 高速前瞻平滑控制（<span className="num-mono font-semibold">G05.1 Q1/Q0</span>，老款 M60 建议关闭）</>
                  )}
                </span>
              </label>
              <label className="flex items-center gap-2 cursor-pointer text-[11px] text-slate-700">
                <input
                  type="checkbox"
                  checked={useLineNumbers}
                  onChange={(e) => onChangeUseLineNumbers(e.target.checked)}
                />
                  <span>输出顺序行号（N10 N20 ...，三菱/FANUC 兼容）</span>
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
            <div className="text-[11px] text-slate-500">
              {plan.machine.controller === 'fluidnc' || plan.machine.controller === 'grbl' || plan.machine.controller === 'siemens_840d'
                ? 'FluidNC / GRBL / Siemens 自动预旋转全部刀路坐标'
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

        {/* 工业后处理器可配置模板（对标 Fusion 360 / UG NX） */}
        {onChangePostConfig && (
          <div className="pt-2 border-t border-slate-100 space-y-2">
            <div className="flex items-center justify-between gap-2">
              <span className="text-[11px] font-semibold text-slate-800">工业后处理器模板与协议配置</span>
              <div className="flex flex-wrap gap-1">
                <button
                  type="button"
                  onClick={() => onChangePostConfig({ ...DEFAULT_POST_CONFIG })}
                  className="px-1.5 py-0.5 rounded bg-slate-100 hover:bg-slate-200 text-[10px] text-slate-700"
                >
                  标准三轴
                </button>
                <button
                  type="button"
                  onClick={() =>
                    onChangePostConfig({
                      ...postConfig,
                      safe_retract_mode: 'g28_g91',
                      end_park_mode: 'g53_x0_y0',
                      xy_before_g43: true,
                      native_helical_arcs: true,
                      arc_format: 'ij',
                    })
                  }
                  className="px-1.5 py-0.5 rounded bg-blue-50 hover:bg-blue-100 text-[10px] text-blue-700"
                >
                  Fusion风格
                </button>
                <button
                  type="button"
                  onClick={() =>
                    onChangePostConfig({
                      ...postConfig,
                      safe_retract_mode: 'g30',
                      end_park_mode: 'none',
                      emit_m01_optional_stop: true,
                      include_summary_header: true,
                    })
                  }
                  className="px-1.5 py-0.5 rounded bg-emerald-50 hover:bg-emerald-100 text-[10px] text-emerald-700"
                >
                  UG风格
                </button>
                <button
                  type="button"
                  onClick={() => {
                    onChangeUseLineNumbers(true);
                    onChangePostConfig({
                      ...postConfig,
                      safe_retract_mode: 'g28_g91',
                      end_park_mode: 'g28_y0',
                      line_ending: 'crlf',
                      coord_decimals: 3,
                    });
                  }}
                  className="px-1.5 py-0.5 rounded bg-amber-50 hover:bg-amber-100 text-[10px] text-amber-700"
                >
                  老机RS232
                </button>
              </div>
            </div>

            <div className="grid grid-cols-2 gap-1.5 text-[11px]">
              <label className="block">
                <span className="text-[10px] text-slate-500">Z 轴回零退刀</span>
                <select
                  value={postConfig.safe_retract_mode}
                  onChange={(e) =>
                    onChangePostConfig({
                      ...postConfig,
                      safe_retract_mode: e.target.value as PostConfig['safe_retract_mode'],
                    })
                  }
                  className="mt-0.5 w-full h-7 px-1.5 rounded border border-[#cfd7e3] bg-white text-[11px]"
                >
                  <option value="g28_g91">G91 G28 Z0.（通用）</option>
                  <option value="g53">G53 G00 Z0.（机械坐标）</option>
                  <option value="g30">G91 G30 Z0.（第二参考点）</option>
                </select>
              </label>

              <label className="block">
                <span className="text-[10px] text-slate-500">程序结束停机位</span>
                <select
                  value={postConfig.end_park_mode}
                  onChange={(e) =>
                    onChangePostConfig({
                      ...postConfig,
                      end_park_mode: e.target.value as PostConfig['end_park_mode'],
                    })
                  }
                  className="mt-0.5 w-full h-7 px-1.5 rounded border border-[#cfd7e3] bg-white text-[11px]"
                >
                  <option value="g28_y0">G91 G28 Y0.（工作台前移）</option>
                  <option value="g53_x0_y0">G53 G00 X0. Y0.</option>
                  <option value="none">仅抬 Z 不回 XY</option>
                </select>
              </label>

              <label className="block">
                <span className="text-[10px] text-slate-500">圆弧指令格式</span>
                <select
                  value={postConfig.arc_format}
                  onChange={(e) =>
                    onChangePostConfig({
                      ...postConfig,
                      arc_format: e.target.value as PostConfig['arc_format'],
                    })
                  }
                  className="mt-0.5 w-full h-7 px-1.5 rounded border border-[#cfd7e3] bg-white text-[11px]"
                >
                  <option value="ij">I / J 圆心增量（推荐）</option>
                  <option value="r">R 半径格式</option>
                </select>
              </label>

              <label className="block">
                <span className="text-[10px] text-slate-500">坐标小数与换行符</span>
                <select
                  value={`${postConfig.coord_decimals}_${postConfig.line_ending}`}
                  onChange={(e) => {
                    const [dec, le] = e.target.value.split('_');
                    onChangePostConfig({
                      ...postConfig,
                      coord_decimals: dec === '4' ? 4 : 3,
                      line_ending: le === 'crlf' ? 'crlf' : 'lf',
                    });
                  }}
                  className="mt-0.5 w-full h-7 px-1.5 rounded border border-[#cfd7e3] bg-white text-[11px]"
                >
                  <option value="3_lf">3 位小数 / LF</option>
                  <option value="4_lf">4 位小数 / LF</option>
                  <option value="3_crlf">3 位小数 / CRLF (RS232)</option>
                  <option value="4_crlf">4 位小数 / CRLF (RS232)</option>
                </select>
              </label>
            </div>

            <div className="grid grid-cols-2 gap-1.5 text-[11px] pt-0.5">
              <label className="flex items-center gap-1.5 cursor-pointer text-slate-700">
                <input
                  type="checkbox"
                  checked={postConfig.native_helical_arcs}
                  onChange={(e) => onChangePostConfig({ ...postConfig, native_helical_arcs: e.target.checked })}
                />
                <span>原生三维螺旋插补</span>
              </label>
              <label className="flex items-center gap-1.5 cursor-pointer text-slate-700">
                <input
                  type="checkbox"
                  checked={postConfig.xy_before_g43}
                  onChange={(e) => onChangePostConfig({ ...postConfig, xy_before_g43: e.target.checked })}
                />
                <span>先移 XY 再下 G43</span>
              </label>
              <label className="flex items-center gap-1.5 cursor-pointer text-slate-700">
                <input
                  type="checkbox"
                  checked={postConfig.emit_m01_optional_stop}
                  onChange={(e) => onChangePostConfig({ ...postConfig, emit_m01_optional_stop: e.target.checked })}
                />
                <span>换刀输出 M01 选停</span>
              </label>
              <label className="flex items-center gap-1.5 cursor-pointer text-slate-700">
                <input
                  type="checkbox"
                  checked={postConfig.pre_stage_next_tool}
                  onChange={(e) => onChangePostConfig({ ...postConfig, pre_stage_next_tool: e.target.checked })}
                />
                <span>ATC 预选下把刀 Txx</span>
              </label>
            </div>
          </div>
        )}
        </div>
      </details>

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
            onClick={() => {
              if (onPrintSetupSheet) void onPrintSetupSheet();
              else window.print();
            }}
            className="inline-flex items-center gap-1 text-[11px] font-medium text-[#2563eb] hover:underline"
          >
            <Printer className="w-3 h-3" />
            打印 / PDF 工艺单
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
          <div className="text-[11px] font-semibold text-slate-600">按顺序装刀清单</div>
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
              <span className="num-mono text-[11px] text-slate-500 shrink-0 ml-2">S{t.rpm}</span>
            </div>
          ))}
        </div>

        <ul className="space-y-1 text-[11px] text-slate-600 list-disc pl-4">
          {plan.setup_sheet.operator_reminders.map((r, i) => (
            <li key={i}>{r}</li>
          ))}
        </ul>
      </div>

      {/* 自定义后处理（高级） */}
      {onChangeCustomGcode && (
        <details className="rounded-md border border-[#d5dce6] bg-white px-2.5 py-2 text-[11px]">
          <summary className="cursor-pointer font-semibold text-slate-800">自定义后处理片段（高级）</summary>
          <p className="mt-1 text-[11px] text-slate-500">
            在程序头之后 / 程序尾之前追加你自己的 G 代码（如 M08 开切削液、M01 选择性暂停、G04 延时）。这些行会一起写进 .nc，并参与安全体检扫描。
          </p>
          <div className="mt-2 grid gap-2">
            <label className="block">
              <span className="text-[11px] text-slate-500">程序开头追加</span>
              <textarea
                value={customGcode.header ?? ''}
                onChange={(e) => onChangeCustomGcode({ ...customGcode, header: e.target.value })}
                rows={2}
                placeholder="例如：M08 ( 开切削液 )"
                className="mt-0.5 w-full px-2 py-1.5 rounded border border-[#cfd7e3] bg-white num-mono text-[11px] text-slate-800"
              />
            </label>
            <label className="block">
              <span className="text-[11px] text-slate-500">程序结尾追加</span>
              <textarea
                value={customGcode.footer ?? ''}
                onChange={(e) => onChangeCustomGcode({ ...customGcode, footer: e.target.value })}
                rows={2}
                placeholder="例如：M09 ( 关切削液 )"
                className="mt-0.5 w-full px-2 py-1.5 rounded border border-[#cfd7e3] bg-white num-mono text-[11px] text-slate-800"
              />
            </label>
          </div>
        </details>
      )}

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
                className={`px-2 py-0.5 rounded text-[11px] num-mono whitespace-nowrap transition-colors ${
                  idx === safeIdx
                    ? 'bg-[#181b20] text-white font-medium'
                    : 'text-slate-600 hover:bg-slate-200/70'
                }`}
              >
                {gf.filename}
              </button>
            ))}
          </div>

          <div className="px-2.5 py-1 bg-[#fafbfd] text-[11px] text-slate-500 border-b border-slate-100 flex justify-between">
            <span className="truncate">{activeFile.operations_summary}</span>
            <span className="num-mono shrink-0 ml-2">{activeFile.line_count} 行</span>
          </div>

<GCodePreview content={activeFile.content} />
        </div>
      )}
    </div>
  );
};
