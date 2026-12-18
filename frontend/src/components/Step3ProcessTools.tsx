import React, { useState } from 'react';
import {
  AlertTriangle,
  CheckCircle2,
  ChevronDown,
  ChevronRight,
  Loader2,
  RefreshCw,
  ShieldAlert,
  Sparkles,
  Wrench,
} from 'lucide-react';
import type {
  AIOptimizeParamsResponse,
  CutAggressiveness,
  CutDirection,
  GlobalCutParams,
  HoleStrategy,
  OperationOverride,
  OperationPlan,
  PartModel,
  PlanResponse,
  SlotStrategy,
  SpindleDirection,
  ToolItem,
} from '../types/cnc';
import { RichTooltip } from './RichTooltip';
import { GlobalCutParamsPanel } from './GlobalCutParamsPanel';

interface Step3ProcessToolsProps {
  part: PartModel;
  plan: PlanResponse | null;
  tools: ToolItem[];
  overrides: OperationOverride[];
  globalCut: GlobalCutParams;
  onChangeGlobalCut: (v: GlobalCutParams) => void;
  cutAggressiveness: CutAggressiveness;
  minimizeToolChanges?: boolean;
  aiParamLoading: boolean;
  aiParamResult: AIOptimizeParamsResponse | null;
  highlightedOpFeatureId: string | null;
  onChangeCutAggressiveness: (v: CutAggressiveness) => void;
  onToggleMinimizeToolChanges?: (v: boolean) => void;
  onOpenTools?: () => void;
  onRequestAIOptimizeParams: () => void;
  onAddSuggestedTool?: (t: any) => void;
  onApplyAIOptimizeParams: (ovs: OperationOverride[]) => void;
  onResetOverrides?: () => void;
  onHighlightFeature: (fid: string | null) => void;
  onSelectFeatureForAI: (fid: string) => void;
  onUpdateOverride: (ov: OperationOverride) => void;
}

export const Step3ProcessTools: React.FC<Step3ProcessToolsProps> = ({
  part,
  plan,
  tools,
  overrides,
  globalCut,
  onChangeGlobalCut,
  cutAggressiveness,
  minimizeToolChanges = true,
  aiParamLoading,
  aiParamResult,
  highlightedOpFeatureId,
  onChangeCutAggressiveness,
  onToggleMinimizeToolChanges,
  onOpenTools,
  onRequestAIOptimizeParams,
  onAddSuggestedTool,
  onApplyAIOptimizeParams: _onApplyAIOptimizeParams,
  onResetOverrides,
  onHighlightFeature,
  onSelectFeatureForAI,
  onUpdateOverride,
}) => {
  const [expandedOpId, setExpandedOpId] = useState<string | null>(null);
  const [showAiParamDetail, setShowAiParamDetail] = useState(false);
  const [openWarnId, setOpenWarnId] = useState<string | null>(null);

  if (!plan) {
    return <div className="text-xs text-slate-500 py-8 text-center">正在计算安全工艺与刀路...</div>;
  }

  const getOv = (fid: string): OperationOverride =>
    overrides.find((o) => o.feature_id === fid) ?? { feature_id: fid };

  // 按「连续同一把刀」分组：换刀位置一目了然，工序列表不再杂乱
  const toolGroups: Array<{
    key: string;
    tool_number: number;
    tool_name: string;
    changeNote: string | null;
    ops: OperationPlan[];
  }> = [];
  for (const op of plan.operations) {
    const last = toolGroups[toolGroups.length - 1];
    if (last && last.tool_number === op.tool_number && !op.tool_change_before) {
      last.ops.push(op);
    } else {
      toolGroups.push({
        key: `g_${op.id}`,
        tool_number: op.tool_number,
        tool_name: op.tool_name,
        changeNote: op.tool_change_before ? op.tool_change_note ?? '需换刀' : null,
        ops: [op],
      });
    }
  }
  const skippedOps = plan.operations.filter((op) => op.skipped);
  const globalCutCount = Object.values(globalCut ?? {}).filter((v) => v !== null && v !== undefined).length;
  const enabledToolCount = tools.filter((t) => t.enabled !== false).length;

  return (
    <div className="space-y-3.5">
      <div className="flex items-start justify-between gap-2">
        <div>
          <h2 className="text-sm font-semibold text-slate-900">③ 自动工艺排序与查刀校验</h2>
          <p className="text-xs text-slate-500 mt-1">
            共 {plan.operations.length} 道工序，换刀 <strong className="text-slate-800">{plan.tool_changes_count}</strong> 次。按刀具分组，悬停高亮 3D 部位；⚠ 点击查看提示。
          </p>
          <p className="text-[10.5px] text-slate-500 mt-1">
            顺序：「机床与毛坯」选机床/材料/毛坯 → 这里设 <b>A 全局</b> → 需要时 <b>B 微调</b> → 「仿真与体检」看仿真 → 「G代码导出」。
          </p>
        </div>
      </div>

      {/* 当前配置一览：一眼看清现在配了什么，不用来回翻 Step2 */}
      <div className="flex flex-wrap items-center gap-x-2 gap-y-1 rounded-md border border-[#d5dce6] bg-[#f7f8fa] px-2.5 py-1.5 text-[10.5px] text-slate-600">
        <span><b className="text-slate-800">机床</b> {plan.machine.short_name}</span>
        <span className="text-slate-300">|</span>
        <span><b className="text-slate-800">材料</b> {plan.material.name}</span>
        <span className="text-slate-300">|</span>
        <span><b className="text-slate-800">毛坯</b> {part.stock_x}×{part.stock_y}×{part.stock_z} mm</span>
        <span className="text-slate-300">|</span>
        <span><b className="text-slate-800">刀</b> {enabledToolCount} 把启用</span>
        <span className="text-slate-300">|</span>
        <span><b className="text-slate-800">全局参数</b> {globalCutCount > 0 ? `已改 ${globalCutCount} 项` : '默认'}</span>
      </div>

      {skippedOps.length > 0 && (
        <div className="rounded-md border border-red-300 bg-red-50 p-2.5 text-[11px] text-red-800 space-y-1">
          <div className="font-semibold flex items-center gap-1">
            ⚠ {skippedOps.length} 道工序已跳过（不会加工，不生成 G 代码；其余工序可导出）
          </div>
          {skippedOps.map((op) => (
            <div key={op.id} className="leading-relaxed">
              · <b>{op.feature_name}</b>：{op.skip_reason || op.messages[0] || '内切空间不足 / 尖角无法加工'}
            </div>
          ))}
          <div className="text-[10.5px] text-red-700">
            3D 里的红色轮廓就是这些特征的位置（图例「已跳过(红)」）。要加工它，请换更小刀、或把尖角/内圆角改成 ≥ 刀半径后再重做。
          </div>
        </div>
      )}

      {/* 分区一：全局设置（整件统一） */}
      <div className="flex items-center gap-1.5 pt-1">
        <span className="text-[11px] font-bold text-slate-800">A · 全局设置</span>
        <span className="text-[10.5px] text-slate-500">整件统一：吃刀风格 · 进给转速 · 切深步距（改一次全生效）</span>
      </div>

      {/* Z轴吃刀保守度档位 + AI 按当前机床/材料深度分析并一键配参 */}
      <div className="rounded-md border border-[#d5dce6] bg-white p-2.5 space-y-2">
        <div className="flex items-center justify-between gap-2">
          <span className="text-[11px] font-semibold text-slate-800">Z 轴吃刀深度风格</span>
          <span className="text-[10px] text-slate-500">默认保守防断刀</span>
        </div>
        <div className="grid grid-cols-3 gap-1">
          {(
            [
              { id: 'conservative', label: '保守安全(推荐)', tip: '压低 Z 单层吃刀深度 ap 与进给，新手首件防闷车防断刀' },
              { id: 'standard', label: '标准车间', tip: '常规车间均衡效率与刀具寿命' },
              { id: 'performance', label: '高效生产', tip: '高刚性机床熟手批量效率优先' },
            ] as Array<{ id: CutAggressiveness; label: string; tip: string }>
          ).map((st) => (
            <button
              key={st.id}
              type="button"
              title={st.tip}
              onClick={() => onChangeCutAggressiveness(st.id)}
              className={`py-1 px-1.5 rounded border text-[10.5px] font-medium transition-colors ${
                cutAggressiveness === st.id
                  ? 'bg-[#181b20] border-[#181b20] text-white'
                  : 'bg-[#f7f8fa] border-[#d5dce6] text-slate-700 hover:bg-slate-100'
              }`}
            >
              {st.label}
            </button>
          ))}
        </div>

        {/* 少换刀优先开关 + 快捷选用本次刀具 */}
        <div className="flex items-center justify-between gap-2 pt-1 border-t border-slate-100">
          {onToggleMinimizeToolChanges ? (
            <label
              className="inline-flex items-center gap-1.5 text-[11px] text-slate-700 cursor-pointer select-none"
              title="尽量复用同一把立铣刀完成螺旋镗孔、型腔、铣槽与外轮廓，大幅减少手动换刀与重对 Z0"
            >
              <input
                type="checkbox"
                checked={minimizeToolChanges}
                onChange={(e) => onToggleMinimizeToolChanges(e.target.checked)}
                className="w-3.5 h-3.5 accent-blue-600 cursor-pointer"
              />
              <span className="font-medium">少换刀优先</span>
              <span className="text-[10px] text-slate-400">（尽量一刀通吃）</span>
            </label>
          ) : (
            <span />
          )}
          {onOpenTools && (
            <button
              type="button"
              onClick={onOpenTools}
              className="inline-flex items-center gap-1 px-2 py-0.5 rounded border border-[#d5dce6] bg-[#f7f8fa] hover:bg-slate-100 text-[10.5px] font-medium text-slate-700 shrink-0"
              title="勾选您手头实际有的刀具，未勾选的刀系统绝不选用"
            >
              <Wrench className="w-3 h-3 text-slate-500" />
              <span>
                选用刀具 ({tools.filter((t) => t.enabled !== false).length}/{tools.length})
              </span>
            </button>
          )}
        </div>

        <button
          type="button"
          disabled={aiParamLoading}
          onClick={onRequestAIOptimizeParams}
          className="w-full h-8 rounded bg-[#2563eb] hover:bg-[#1d4ed8] disabled:bg-blue-300 text-white text-[11px] font-medium inline-flex items-center justify-center gap-1.5 transition-colors shadow-sm"
        >
          {aiParamLoading ? (
            <Loader2 className="w-3.5 h-3.5 animate-spin" />
          ) : (
            <Sparkles className="w-3.5 h-3.5" />
          )}
          <span>
            {aiParamLoading
              ? 'AI 正在按机床主轴 / 冷却 / 材料 / 刀具综合计算...'
              : 'AI 一键推荐合理进给（按机床主轴 + 冷却 + 材料 + 刀综合算）'}
          </span>
        </button>

        {aiParamResult && (
          <div className="rounded border border-emerald-200 bg-emerald-50/80 p-2 space-y-1.5 text-[11px]">
            <div className="flex items-center justify-between gap-1.5">
              <div className="flex items-center gap-1 min-w-0">
                <CheckCircle2 className="w-3.5 h-3.5 text-emerald-600 shrink-0" />
                <span className="font-semibold text-emerald-950 truncate">
                  已直接应用 {aiParamResult.overrides.length} 道保守参数
                </span>
              </div>
              <div className="flex items-center gap-1 shrink-0">
                {onResetOverrides && (
                  <button
                    type="button"
                    onClick={onResetOverrides}
                    className="px-1.5 py-0.5 rounded border border-emerald-300 bg-white hover:bg-emerald-100 text-[10px] text-emerald-800 font-medium"
                  >
                    恢复默认
                  </button>
                )}
                <button
                  type="button"
                  onClick={() => setShowAiParamDetail((v) => !v)}
                  className="px-1.5 py-0.5 rounded text-[10px] text-slate-600 hover:bg-white inline-flex items-center gap-0.5"
                >
                  <span>{showAiParamDetail ? '收起' : '详情'}</span>
                </button>
              </div>
            </div>
            {(aiParamResult.suggested_tools?.length ?? 0) > 0 && (
              <div className="rounded border border-blue-200 bg-blue-50/80 p-1.5 space-y-1 text-[10.5px]">
                <div className="font-semibold text-blue-900">AI 建议补一把刀（加上就会自动走摆线铣槽等更合理的刀路）</div>
                {(aiParamResult.suggested_tools ?? []).map((st, si) => (
                  <div key={si} className="flex items-center justify-between gap-2 rounded bg-white border border-blue-100 px-1.5 py-1">
                    <div className="min-w-0 text-slate-700 leading-snug">
                      <b>{st.name}</b>　Ø{st.diameter} · {st.flutes}刃 · 刃长{st.flute_length} · 悬伸{st.stickout}
                      {st.reason && <div className="text-slate-500">{st.reason}</div>}
                    </div>
                    {onAddSuggestedTool && (
                      <button type="button" onClick={() => onAddSuggestedTool(st)}
                        className="shrink-0 px-2 py-0.5 rounded bg-[#2563eb] text-white text-[10.5px] font-medium hover:bg-[#1d4ed8]">
                        + 一键添加这把刀
                      </button>
                    )}
                  </div>
                ))}
              </div>
            )}
            {showAiParamDetail && (
              <div className="space-y-1.5 pt-1 border-t border-emerald-200/70">
                <p className="text-[10.5px] text-slate-700 leading-relaxed">{aiParamResult.summary}</p>
                {aiParamResult.recommendations.length > 0 && (
                  <div className="space-y-1 max-h-36 overflow-y-auto pr-0.5">
                    {aiParamResult.recommendations.map((rec) => (
                      <div key={rec.feature_id} className="rounded bg-white border border-emerald-100 px-2 py-1">
                        <div className="flex items-center justify-between gap-1 font-medium text-slate-800">
                          <span className="truncate">{rec.feature_name}</span>
                          <span className="num-mono text-[10px] text-blue-800 shrink-0">
                            S{rec.rpm} · F{rec.feed_xy} · Z下刀 {rec.step_down}mm
                          </span>
                        </div>
                        <div className="text-[10px] text-slate-500 mt-0.5">{rec.reason}</div>
                      </div>
                    ))}
                  </div>
                )}
              </div>
            )}
          </div>
        )}
      </div>

      <GlobalCutParamsPanel
        value={globalCut}
        onChange={onChangeGlobalCut}
        hasOverrides={overrides.length > 0}
        onClearOverrides={onResetOverrides}
      />

      {/* 分区二：每道工序微调（可选） */}
      <div className="flex items-center gap-1.5 pt-1">
        <span className="text-[11px] font-bold text-slate-800">B · 每道工序微调（可选）</span>
        <span className="text-[10.5px] text-slate-500">默认已按全局值算好；点开某道工序可单独覆盖（优先于全局）</span>
      </div>

      <div className="space-y-2.5">
        {toolGroups.map((g) => (
          <div key={g.key} className="rounded-md border border-[#d5dce6] bg-white overflow-hidden">
            {/* 刀具分组头：同一把刀的工序归在一起，换刀一目了然 */}
            <div className="flex items-center gap-2 px-3 py-1.5 bg-[#eef0f4] border-b border-[#e1e5ec]">
              <Wrench className="w-3 h-3 text-slate-500 shrink-0" />
              <span className="font-mono text-[11px] font-semibold text-slate-800">
                {g.tool_number > 0 ? `T${String(g.tool_number).padStart(2, '0')}` : '缺刀'}
              </span>
              <span className="text-[11px] text-slate-600 truncate flex-1" title={g.tool_name}>
                {g.tool_name}
              </span>
              {g.changeNote && (
                <span
                  className="inline-flex items-center gap-0.5 px-1.5 py-0.5 rounded bg-slate-800 text-amber-300 text-[10px] shrink-0"
                  title={g.changeNote}
                >
                  <RefreshCw className="w-2.5 h-2.5" />
                  换刀
                </span>
              )}
              <span className="text-[10px] text-slate-400 shrink-0">{g.ops.length} 道</span>
            </div>

            <div className="divide-y divide-slate-100">
              {g.ops.map((op: OperationPlan) => {
                const isExpanded = expandedOpId === op.id;
                const isHighlighted = highlightedOpFeatureId === op.feature_id;
                const feat = part.features.find((f) => f.id === op.feature_id);
                const ov = getOv(op.feature_id);
                const hasIssue = op.status !== 'ok' && op.messages.length > 0;
                const warnOpen = openWarnId === op.id;
                const summary = [
                  `S${op.rpm}`,
                  `F${op.feed_xy}`,
                  op.cut_direction_used && op.cut_direction_used !== 'na'
                    ? op.cut_direction_used === 'climb'
                      ? '顺铣'
                      : '逆铣'
                    : null,
                  op.spindle_direction === 'M04' ? '反转M04' : null,
                  op.op_type === 'peck_drill' && op.drill_mode
                    ? op.drill_mode === 'straight'
                      ? '直钻'
                      : op.drill_mode === 'chipbreak'
                        ? `G73断屑 Q${op.peck_q}`
                        : `G83排屑 Q${op.peck_q}`
                    : null,
                ]
                  .filter(Boolean)
                  .join(' · ');

                return (
                  <div
                    key={op.id}
                    onMouseEnter={() => onHighlightFeature(op.feature_id)}
                    onMouseLeave={() => onHighlightFeature(null)}
                    className={`transition-colors ${isHighlighted ? 'bg-blue-50/60' : 'bg-white'}`}
                  >
                    <div className="px-3 py-2">
                      <div className="flex items-center gap-2">
                        <span className="w-5 h-5 rounded-full bg-slate-100 text-slate-500 font-mono text-[10px] flex items-center justify-center shrink-0">
                          {op.order}
                        </span>
                        <div className="min-w-0 flex-1">
                          <div className="flex items-baseline gap-1.5">
                            <span className="text-xs font-medium text-slate-900 truncate">{op.feature_name}</span>
                            {op.skipped && (
                              <span className="px-1 py-0.5 rounded border border-red-300 bg-red-100 text-red-700 text-[9.5px] font-semibold shrink-0">
                                已跳过
                              </span>
                            )}
                            <span className="text-[10px] text-slate-400 shrink-0">{op.op_label}</span>
                          </div>
                          {op.tool_number > 0 && !op.skipped && (
                            <div className="mt-0.5 text-[10.5px] font-mono text-slate-500">{summary}</div>
                          )}
                        </div>

                        {op.status === 'ok' ? (
                          <CheckCircle2 className="w-4 h-4 text-emerald-500 shrink-0" />
                        ) : (
                          <button
                            type="button"
                            title={warnOpen ? '点击隐藏提示' : '点击查看提示'}
                            onClick={() => setOpenWarnId(warnOpen ? null : op.id)}
                            className={`p-0.5 rounded shrink-0 hover:bg-slate-100 ${
                              warnOpen ? 'bg-slate-100' : ''
                            }`}
                          >
                            {op.status === 'error' ? (
                              <ShieldAlert className="w-4 h-4 text-red-600" />
                            ) : (
                              <AlertTriangle className="w-4 h-4 text-amber-500" />
                            )}
                          </button>
                        )}
                        <button
                          type="button"
                          title={isExpanded ? '收起详情' : '展开详情与参数'}
                          onClick={() => setExpandedOpId(isExpanded ? null : op.id)}
                          className="p-0.5 rounded text-slate-400 hover:text-slate-800 hover:bg-slate-100 shrink-0"
                        >
                          {isExpanded ? <ChevronDown className="w-4 h-4" /> : <ChevronRight className="w-4 h-4" />}
                        </button>
                      </div>

                      {/* 点击感叹号才显示的提示（再点隐藏） */}
                      {op.skipped && (
                        <div className="mt-1.5 rounded px-2 py-1.5 text-[10.5px] leading-relaxed bg-red-50 text-red-800 border border-red-100">
                          ⛔ 已跳过：{op.skip_reason || op.messages[0] || '无法按模型加工'}（不会写入 G 代码）
                        </div>
                      )}
                      {hasIssue && warnOpen && (
                        <div
                          className={`mt-2 rounded px-2 py-1.5 text-[11px] leading-relaxed space-y-1 ${
                            op.status === 'error'
                              ? 'bg-red-50 text-red-800 border border-red-100'
                              : 'bg-amber-50 text-amber-900 border border-amber-100'
                          }`}
                        >
                          {op.messages.map((m, mi) => (
                            <div key={mi}>{m}</div>
                          ))}
                        </div>
                      )}

                      {/* 详情：完整切削参数标签 + 推荐依据 + AI 入口 */}
                      {isExpanded && (
                        <div className="mt-2 space-y-2">
                          {op.tool_number > 0 && (
                            <div className="flex flex-wrap items-center gap-1.5 text-[10px] font-mono text-slate-600">
                              <span className="px-1.5 py-0.5 rounded bg-slate-50 border border-slate-200">
                                S{op.rpm} {op.spindle_direction ?? 'M03'}
                              </span>
                              <span className="px-1.5 py-0.5 rounded bg-slate-50 border border-slate-200">
                                粗F{op.feed_xy}
                              </span>
                              {op.feed_finish && op.feed_finish !== op.feed_xy && (
                                <span className="px-1.5 py-0.5 rounded bg-emerald-50 border border-emerald-200 text-emerald-800">
                                  精F{op.feed_finish}
                                </span>
                              )}
                              <span className="px-1.5 py-0.5 rounded bg-slate-50 border border-slate-200">
                                ap {op.step_down} / ae {op.step_over}
                              </span>
                              {op.corner_decel_pct != null && op.corner_decel_pct < 95 && (
                                <span className="px-1.5 py-0.5 rounded bg-violet-50 border border-violet-200 text-violet-800 font-sans">
                                  拐角减速 {op.corner_decel_pct}%
                                </span>
                              )}
                              {op.anti_witness_mark && (
                                <span className="px-1.5 py-0.5 rounded bg-slate-100 border border-slate-200 text-slate-700 font-sans">
                                  去接刀纹{op.spring_pass ? '+光刀' : ''}
                                </span>
                              )}
                              {op.use_cutter_comp && (
                                <span className="px-1.5 py-0.5 rounded bg-indigo-50 border border-indigo-200 text-indigo-800">
                                  G41/42 D{String(op.tool_number).padStart(2, '0')}
                                </span>
                              )}
                              <span className="px-1.5 py-0.5 rounded bg-sky-50 border border-sky-200 text-sky-800 font-sans">
                                {op.coolant_mode === 'flood' ? '水冷 M08' : op.coolant_mode === 'mql_mist' ? '雾冷 M07' : '干切吹气'}
                              </span>
                              <span
                                className={`px-1.5 py-0.5 rounded border font-sans ${
                                  op.load_percent > 75
                                    ? 'bg-amber-50 border-amber-200 text-amber-800'
                                    : 'bg-emerald-50 border-emerald-200 text-emerald-800'
                                }`}
                              >
                                负荷 {op.load_percent}%
                              </span>
                            </div>
                          )}
                          {op.param_recommendation && (
                            <div className="rounded px-2 py-1 bg-[#f4f7fb] border border-[#dce4f0] text-[10.5px] text-slate-600 leading-relaxed">
                              {op.param_recommendation}
                            </div>
                          )}
                          {op.status === 'ok' && op.messages.length > 0 && (
                            <div className="text-[10.5px] text-slate-500 leading-relaxed">{op.messages.join(' ')}</div>
                          )}
                          <button
                            type="button"
                            onClick={() => onSelectFeatureForAI(op.feature_id)}
                            className="text-[11px] font-medium text-blue-700 hover:text-blue-900 hover:underline"
                          >
                            选中该部位让 AI 审查 / 改尺寸
                          </button>
                        </div>
                      )}
                    </div>
                {isExpanded && (
                  <div className="px-3 pb-3 pt-2 bg-slate-50/80 border-t border-slate-200 rounded-b-xl space-y-2.5 text-xs">
                    <div className="grid grid-cols-1 gap-2">
                      <label className="block">
                        <span className="text-[11px] text-slate-600">手动指定刀具</span>
                        <select
                          value={ov.tool_id ?? op.tool_id ?? ''}
                          onChange={(e) =>
                            onUpdateOverride({ ...ov, tool_id: e.target.value || null })
                          }
                          className="mt-0.5 w-full h-8 px-2 rounded-md border border-slate-300 bg-white text-xs"
                        >
                          <option value="">自动匹配推荐刀具</option>
                          {tools.map((t) => (
                            <option key={t.id} value={t.id}>
                              T{String(t.t_number).padStart(2, '0')} · {t.name} (Ø{t.diameter})
                            </option>
                          ))}
                        </select>
                      </label>

                      {/* 主轴转向（M03 正转右旋 / M04 反转左旋，自动同步镜像顺逆铣走刀与 G41/G42） */}
                      <div>
                        <span className="text-[11px] text-slate-600 block mb-1">
                          主轴正反转（自动联动顺/逆铣 G02/G03 旋向）
                        </span>
                        <div className="grid grid-cols-2 gap-1">
                          {(
                            [
                              { v: 'M03', label: 'M03 正转（常规右旋刀）' },
                              { v: 'M04', label: 'M04 反转（左旋刀 / 特殊工艺）' },
                            ] as Array<{ v: SpindleDirection; label: string }>
                          ).map((item) => {
                            const cur = ov.spindle_direction ?? op.spindle_direction ?? 'M03';
                            return (
                              <button
                                key={item.v}
                                type="button"
                                onClick={() => onUpdateOverride({ ...ov, spindle_direction: item.v })}
                                className={`py-1 rounded border text-[11px] font-medium ${
                                  cur === item.v
                                    ? item.v === 'M04'
                                      ? 'bg-amber-600 border-amber-600 text-white'
                                      : 'bg-blue-700 border-blue-700 text-white'
                                    : 'bg-white border-slate-200 text-slate-700'
                                }`}
                              >
                                {item.label}
                              </button>
                            );
                          })}
                        </div>
                      </div>

                      {feat?.type === 'hole' && (
                        <div>
                          <div className="flex items-center gap-1 mb-1">
                            <span className="text-[11px] text-slate-600">孔加工方式</span>
                            <RichTooltip glossaryKey="helical_bore" />
                          </div>
                          <div className="grid grid-cols-3 gap-1">
                            {(
                              [
                                { v: 'auto', label: '自动判断' },
                                { v: 'peck_drill', label: '麻花钻啄钻' },
                                { v: 'helical_bore', label: '螺旋镗孔' },
                              ] as Array<{ v: HoleStrategy; label: string }>
                            ).map((item) => {
                              const cur = ov.hole_strategy ?? feat.hole_strategy;
                              return (
                                <button
                                  key={item.v}
                                  type="button"
                                  onClick={() => onUpdateOverride({ ...ov, hole_strategy: item.v })}
                                  className={`py-1 rounded border text-[11px] font-medium ${
                                    cur === item.v
                                      ? 'bg-blue-700 border-blue-700 text-white'
                                      : 'bg-white border-slate-200 text-slate-700'
                                  }`}
                                >
                                  {item.label}
                                </button>
                              );
                            })}
                          </div>
                        </div>
                      )}

                      {feat && (feat.type === 'pocket' || feat.type === 'slot' || feat.type === 'contour') && (
                        <div className="space-y-2 pt-1 border-t border-slate-200/80">
                          <div>
                            <div className="flex items-center gap-1 mb-1">
                              <span className="text-[11px] text-slate-600">顺铣 / 逆铣方向</span>
                              <RichTooltip glossaryKey="cut_direction_wm" />
                            </div>
                            <div className="grid grid-cols-3 gap-1">
                              {(
                                [
                                  { v: 'auto', label: '自动匹配' },
                                  { v: 'climb', label: '顺铣（光亮）' },
                                  { v: 'conventional', label: '逆铣（防拉刀）' },
                                ] as Array<{ v: CutDirection; label: string }>
                              ).map((item) => {
                                const cur = ov.cut_direction ?? feat.cut_direction ?? 'auto';
                                return (
                                  <button
                                    key={item.v}
                                    type="button"
                                    onClick={() => onUpdateOverride({ ...ov, cut_direction: item.v })}
                                    className={`py-1 rounded border text-[11px] font-medium ${
                                      cur === item.v
                                        ? 'bg-blue-700 border-blue-700 text-white'
                                        : 'bg-white border-slate-200 text-slate-700'
                                    }`}
                                  >
                                    {item.label}
                                  </button>
                                );
                              })}
                            </div>
                          </div>

                          {feat.type === 'slot' && (
                            <div>
                              <span className="text-[11px] text-slate-600 block mb-1">铣槽工艺</span>
                              <div className="grid grid-cols-2 gap-1">
                                {(
                                  [
                                    { v: 'trochoidal', label: '摆线铣槽（A3钢防断刀）' },
                                    { v: 'linear_ramp', label: '斜坡直槽分层' },
                                  ] as Array<{ v: SlotStrategy; label: string }>
                                ).map((item) => {
                                  const cur = ov.slot_strategy ?? feat.slot_strategy ?? 'trochoidal';
                                  return (
                                    <button
                                      key={item.v}
                                      type="button"
                                      onClick={() => onUpdateOverride({ ...ov, slot_strategy: item.v })}
                                      className={`py-1 rounded border text-[11px] font-medium ${
                                        cur === item.v
                                          ? 'bg-blue-700 border-blue-700 text-white'
                                          : 'bg-white border-slate-200 text-slate-700'
                                      }`}
                                    >
                                      {item.label}
                                    </button>
                                  );
                                })}
                              </div>
                            </div>
                          )}

                          <div className="flex flex-wrap items-center gap-3 pt-0.5">
                            <label className="inline-flex items-center gap-1.5 text-[11px] text-slate-700 cursor-pointer">
                              <input
                                type="checkbox"
                                checked={ov.anti_witness_mark ?? op.anti_witness_mark ?? true}
                                onChange={(e) =>
                                  onUpdateOverride({ ...ov, anti_witness_mark: e.target.checked })
                                }
                              />
                              <span>全刃侧铣 + 圆弧切入去接刀纹</span>
                            </label>
                            <label className="inline-flex items-center gap-1.5 text-[11px] text-slate-700 cursor-pointer">
                              <input
                                type="checkbox"
                                checked={ov.spring_pass ?? op.spring_pass ?? false}
                                onChange={(e) =>
                                  onUpdateOverride({ ...ov, spring_pass: e.target.checked })
                                }
                              />
                              <span>增加一刀弹簧光刀</span>
                            </label>
                            {plan.machine.controller !== 'fluidnc' && plan.machine.controller !== 'grbl' && plan.machine.controller !== 'siemens_840d' && (
                              <label
                                className="inline-flex items-center gap-1.5 text-[11px] text-slate-700 cursor-pointer"
                                title="精修最后一刀输出 G41/G42 D 半径补偿，车间首件超差 0.02mm 可直接改机床 D 补"
                              >
                                <input
                                  type="checkbox"
                                  checked={ov.use_cutter_comp ?? op.use_cutter_comp ?? false}
                                  onChange={(e) =>
                                    onUpdateOverride({ ...ov, use_cutter_comp: e.target.checked })
                                  }
                                />
                                <span>开启 G41/G42 半径补偿（车间微调公差）</span>
                              </label>
                            )}
                          </div>
                        </div>
                      )}

                      <div className="grid grid-cols-3 gap-2">
                        <label>
                          <span className="text-[10px] text-slate-500 flex items-center gap-0.5">
                            转速 S <RichTooltip glossaryKey="rpm_feed" />
                          </span>
                          <input
                            type="number"
                            step="100"
                            value={ov.rpm ?? op.rpm}
                            onChange={(e) => onUpdateOverride({ ...ov, rpm: Number(e.target.value) || op.rpm })}
                            className="mt-0.5 w-full h-7 px-1.5 rounded border border-slate-300 bg-white font-mono text-xs"
                          />
                        </label>
                        <label>
                          <span className="text-[10px] text-slate-500">进给 F</span>
                          <input
                            type="number"
                            step="20"
                            value={ov.feed_xy ?? op.feed_xy}
                            onChange={(e) => onUpdateOverride({ ...ov, feed_xy: Number(e.target.value) || op.feed_xy })}
                            className="mt-0.5 w-full h-7 px-1.5 rounded border border-slate-300 bg-white font-mono text-xs"
                          />
                        </label>
                        <label>
                          <span className="text-[10px] text-slate-500 flex items-center gap-0.5">
                            每层切深 <RichTooltip glossaryKey="step_down" />
                          </span>
                          <input
                            type="number"
                            step="0.1"
                            value={ov.step_down ?? op.step_down}
                            onChange={(e) =>
                              onUpdateOverride({ ...ov, step_down: Number(e.target.value) || op.step_down })
                            }
                            className="mt-0.5 w-full h-7 px-1.5 rounded border border-slate-300 bg-white font-mono text-xs"
                          />
                        </label>
                      </div>

                      <div className="grid grid-cols-2 gap-2 mt-2">
                        <label>
                          <span className="text-[10px] text-slate-500 flex items-center gap-0.5">
                            精修进给 F <RichTooltip glossaryKey="feed_finish" />
                          </span>
                          <input
                            type="number"
                            step="20"
                            value={ov.feed_finish ?? op.feed_finish}
                            onChange={(e) =>
                              onUpdateOverride({ ...ov, feed_finish: Number(e.target.value) || op.feed_finish })
                            }
                            className="mt-0.5 w-full h-7 px-1.5 rounded border border-slate-300 bg-white font-mono text-xs"
                          />
                        </label>
                        {(op.op_type === 'pocket_adaptive' || op.op_type === 'slot_mill' || op.op_type === 'slot_trochoidal') ? (
                          <label>
                            <span className="text-[10px] text-slate-500 flex items-center gap-0.5">
                              拐角减速 %（转角进给） <RichTooltip glossaryKey="corner_decel" />
                            </span>
                            <input
                              type="number"
                              step="5"
                              min={45}
                              max={100}
                              value={ov.corner_decel_pct ?? op.corner_decel_pct}
                              onChange={(e) =>
                                onUpdateOverride({
                                  ...ov,
                                  corner_decel_pct: Number(e.target.value) || op.corner_decel_pct,
                                })
                              }
                              className="mt-0.5 w-full h-7 px-1.5 rounded border border-slate-300 bg-white font-mono text-xs"
                            />
                            <span className="block mt-0.5 text-[9.5px] leading-tight text-slate-400">
                              ≈ 转角进给 F
                              {Math.max(
                                40,
                                Math.round(
                                  ((ov.feed_finish ?? op.feed_finish ?? 0) *
                                    Math.max(0.45, Math.min(1, (ov.corner_decel_pct ?? op.corner_decel_pct ?? 100) / 100))) /
                                    5,
                                ) * 5,
                              )}{' '}
                              = 精修进给 × 百分比
                            </span>
                          </label>
                        ) : (
                          <div />
                        )}
                      </div>

                      {op.op_type === 'slot_mill' &&
                        part.features.find((f) => f.id === op.feature_id)?.span_axis && (
                          <label className="block mt-2">
                            <span className="text-[10px] text-slate-500 flex items-center gap-0.5">
                              通槽两端延伸 (mm) <RichTooltip glossaryKey="overshoot" />
                            </span>
                            <input
                              type="number"
                              step="0.5"
                              min={0}
                              max={50}
                              value={ov.overshoot_mm ?? ''}
                              placeholder="留空=刀半径+2mm"
                              onChange={(e) =>
                                onUpdateOverride({
                                  ...ov,
                                  overshoot_mm: e.target.value === '' ? null : Number(e.target.value),
                                })
                              }
                              className="mt-0.5 w-full h-7 px-1.5 rounded border border-slate-300 bg-white font-mono text-xs"
                            />
                            <span className="text-[10px] text-slate-400">
                              0=不延伸；留空=自动（刀半径+2mm）。AI 也能改，例如说「通槽两端各延伸 5mm」。
                            </span>
                          </label>
                        )}
                      <div className="grid grid-cols-2 gap-2 mt-2">
                        <label>
                          <span className="text-[10px] text-slate-500">下刀进给 Fz</span>
                          <input
                            type="number"
                            step="10"
                            value={ov.feed_z ?? op.feed_z}
                            onChange={(e) => onUpdateOverride({ ...ov, feed_z: Number(e.target.value) || op.feed_z })}
                            className="mt-0.5 w-full h-7 px-1.5 rounded border border-slate-300 bg-white font-mono text-xs"
                          />
                        </label>
                        <label>
                          <span className="text-[10px] text-slate-500">斜插进给 Framp</span>
                          <input
                            type="number"
                            step="10"
                            value={ov.feed_ramp ?? op.feed_ramp ?? ''}
                            placeholder="留空=自动 70% F"
                            onChange={(e) =>
                              onUpdateOverride({ ...ov, feed_ramp: e.target.value === '' ? null : Number(e.target.value) })
                            }
                            className="mt-0.5 w-full h-7 px-1.5 rounded border border-slate-300 bg-white font-mono text-xs"
                          />
                        </label>
                        {op.op_type === 'pocket_adaptive' && (
                          <label>
                            <span className="text-[10px] text-slate-500">斜插角度 (°)</span>
                            <input
                              type="number"
                              step="0.5"
                              min={0.5}
                              max={45}
                              value={ov.ramp_angle_deg ?? ''}
                              placeholder="留空=自动"
                              onChange={(e) =>
                                onUpdateOverride({
                                  ...ov,
                                  ramp_angle_deg: e.target.value === '' ? null : Number(e.target.value),
                                })
                              }
                              className="mt-0.5 w-full h-7 px-1.5 rounded border border-slate-300 bg-white font-mono text-xs"
                            />
                            <span className="block mt-0.5 text-[9.5px] leading-tight text-slate-400">
                              角度越大坡道越短；只对型腔螺旋/斜插下刀生效
                            </span>
                          </label>
                        )}
                        <label>
                          <span className="text-[10px] text-slate-500">最大进给上限 Fmax</span>
                          <input
                            type="number"
                            step="10"
                            value={ov.max_feed_xy ?? ''}
                            placeholder="留空=不限制"
                            onChange={(e) =>
                              onUpdateOverride({ ...ov, max_feed_xy: e.target.value === '' ? null : Number(e.target.value) })
                            }
                            className="mt-0.5 w-full h-7 px-1.5 rounded border border-slate-300 bg-white font-mono text-xs"
                          />
                        </label>
                        <label>
                          <span className="text-[10px] text-slate-500">步距 ae</span>
                          <input
                            type="number"
                            step="0.1"
                            value={ov.step_over ?? op.step_over}
                            onChange={(e) => onUpdateOverride({ ...ov, step_over: Number(e.target.value) || op.step_over })}
                            className="mt-0.5 w-full h-7 px-1.5 rounded border border-slate-300 bg-white font-mono text-xs"
                          />
                        </label>
                      </div>
                      <div className="text-[10px] text-slate-400 mt-1">
                        这些是“每道工序”的工艺参数。想让系统按机床功率/主轴/冷却/材料/刀综合重算，点上方「AI 分析我的机床与材料，自动推荐保守 Z 下刀与进给」。
                      </div>
                    </div>
                  </div>
                )}
                  </div>
                );
              })}
            </div>
          </div>
        ))}
      </div>
    </div>
  );
};
