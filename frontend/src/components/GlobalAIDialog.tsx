import React, { useEffect, useRef, useState } from 'react';
import { CheckCircle2, Loader2, Play, Sparkles, X } from 'lucide-react';
import { runGlobalCommand } from '../api/client';
import type {
  AgentSettings,
  AIProviderConfig,
  GlobalCommandResponse,
  GlobalOption,
  MachineProfile,
  OperationOverride,
  PartModel,
  ToolItem,
} from '../types/cnc';

interface GlobalAIDialogProps {
  open: boolean;
  onClose: () => void;
  part: PartModel | null;
  machine: MachineProfile | null;
  machines: GlobalOption[];
  materials: GlobalOption[];
  tools: ToolItem[];
  overrides: OperationOverride[];
  settings: AgentSettings;
  aiConfig: AIProviderConfig;
  onApply: (result: GlobalCommandResponse) => void;
}

const EXAMPLES = [
  '把机床换成 Haas VF-2',
  '把材料换成 6061 铝',
  '打开高速平滑，并打开圆弧插补',
  '所有孔转速降到 1500、进给 200',
  '通槽两端各延伸 5mm',
  '用 T5 Ø4 立铣刀加工这个槽',
  '关闭翻面程序',
];

const SETTING_LABELS: Partial<Record<keyof AgentSettings, string>> = {
  use_arcs: '圆弧插补 G02/G03',
  use_line_numbers: '顺序行号',
  use_hsm_smoothing: '高速平滑',
  include_flip_setup: '第二序翻面程序',
  work_rotation_deg: '毛坯偏角补偿',
  include_dry_run_trace: '试走描边程序',
  include_soft_jaw_fixture: '软爪治具程序',
  minimize_tool_changes: '少换刀优先',
  cut_aggressiveness: '加工激进程度',
  tool_change_mode: '换刀方式',
};

/**
 * 全局 AI 助手：在任何步骤都能用一句大白话改机床 / 材料 / 后处理 / 工艺参数。
 * 仍然只返回候选，必须用户点「应用」。
 */
export const GlobalAIDialog: React.FC<GlobalAIDialogProps> = ({
  open,
  onClose,
  part,
  machine,
  machines,
  materials,
  tools,
  overrides,
  settings,
  aiConfig,
  onApply,
}) => {
  const dialogRef = useRef<HTMLDialogElement | null>(null);
  const [goal, setGoal] = useState('');
  const [loading, setLoading] = useState(false);
  const [result, setResult] = useState<GlobalCommandResponse | null>(null);
  const [errorMsg, setErrorMsg] = useState('');

  useEffect(() => {
    const dlg = dialogRef.current;
    if (!dlg) return;
    if (open && !dlg.open) dlg.showModal();
    else if (!open && dlg.open) dlg.close();
  }, [open]);

  useEffect(() => {
    if (open) {
      setResult(null);
      setErrorMsg('');
    }
  }, [open]);

  const run = async () => {
    if (!part || !machine || loading || !goal.trim()) return;
    setLoading(true);
    setResult(null);
    setErrorMsg('');
    try {
      const res = await runGlobalCommand({
        goal: goal.trim(),
        part,
        machine,
        machines,
        materials,
        tools,
        overrides,
        settings,
        ai_config: aiConfig,
      });
      setResult(res);
    } catch (e) {
      setErrorMsg(String(e));
    } finally {
      setLoading(false);
    }
  };

  const settingDiffs = result?.settings
    ? (Object.keys(SETTING_LABELS) as (keyof AgentSettings)[]).filter(
        (k) => result.settings && result.settings[k] !== settings[k],
      )
    : [];

  return (
    <dialog
      ref={dialogRef}
      aria-labelledby="global-ai-title"
      className="w-[min(640px,94vw)]"
      onCancel={(e) => {
        e.preventDefault();
        if (!loading) onClose();
      }}
    >
      <div className="flex flex-col max-h-[88vh]">
        <div className="px-5 py-3.5 border-b border-slate-200 flex items-center justify-between bg-slate-50">
          <div className="flex items-start gap-2">
            <Sparkles className="w-5 h-5 text-violet-600 mt-0.5" />
            <div>
              <h1 id="global-ai-title" className="text-sm font-semibold text-slate-900">
                全局 AI 助手 · 任何步骤都能用
              </h1>
              <p className="text-[11px] text-slate-500 mt-0.5">
                一句大白话修改机床、材料、后处理开关、工艺参数；只给候选，必须你点「应用」。
              </p>
            </div>
          </div>
          <button type="button" onClick={onClose} disabled={loading} aria-label="关闭全局 AI" className="p-1.5 rounded-lg text-slate-400 hover:text-slate-700 hover:bg-slate-200/70">
            <X className="w-4 h-4" />
          </button>
        </div>

        <div className="p-5 space-y-3 overflow-y-auto text-xs">
          <textarea
            value={goal}
            onChange={(e) => setGoal(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === 'Enter' && !e.shiftKey && !e.nativeEvent.isComposing) {
                e.preventDefault();
                void run();
              }
            }}
            rows={2}
            placeholder="例如：把机床换成 Haas VF-2 / 打开高速平滑 / 所有孔转速 1500 / 通槽两端延伸 5mm / 用 T5 刀"
            className="w-full rounded-md border border-slate-300 bg-white p-2 text-xs"
          />
          <div className="flex flex-wrap gap-1.5">
            {EXAMPLES.map((ex) => (
              <button
                key={ex}
                type="button"
                onClick={() => setGoal(ex)}
                className="px-2 py-0.5 rounded-full border border-slate-200 bg-slate-50 hover:bg-slate-100 text-[10.5px] text-slate-600"
              >
                {ex}
              </button>
            ))}
          </div>
          <div className="flex items-center gap-2">
            <span className="text-[10.5px] text-slate-400">
              刀具: {tools.filter((t) => t.enabled !== false).slice(0, 5).map((t) => 'T' + t.t_number + ' Ø' + t.diameter).join(' · ')}
            </span>
            <button
              type="button"
              onClick={() => void run()}
              disabled={loading || !part || !machine || !goal.trim()}
              className="ml-auto h-8 px-3 rounded-md bg-violet-700 hover:bg-violet-800 disabled:bg-slate-300 text-white text-xs font-medium inline-flex items-center gap-1.5"
            >
              {loading ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <Play className="w-3.5 h-3.5" />}
              {loading ? 'AI 正在理解…' : '生成全局调整方案'}
            </button>
          </div>

          {errorMsg && (
            <div className="rounded-md border border-red-200 bg-red-50 px-3 py-2 text-[11px] text-red-800">{errorMsg}</div>
          )}

          {result && (
            <div className="space-y-2">
              <div className={`rounded-md border px-3 py-2 ${result.used_live_ai ? 'border-emerald-200 bg-emerald-50 text-emerald-900' : 'border-amber-200 bg-amber-50 text-amber-900'}`}>
                <div className="font-semibold flex items-center gap-1.5">
                  <CheckCircle2 className="w-3.5 h-3.5" />
                  {result.summary}
                </div>
                {result.provider_label && <div className="text-[10.5px] opacity-75 mt-0.5">{result.provider_label}</div>}
              </div>
              {result.used_live_ai && (
                <div className="rounded-md border border-slate-200 bg-slate-50 px-3 py-2 text-[11px] text-slate-700 space-y-1">
                  <div className="font-semibold text-slate-800">将应用的更改</div>
                  {result.machine_id && <div>· 机床 → {machines.find((m) => m.id === result.machine_id)?.name || result.machine_id}</div>}
                  {result.material_id && <div>· 材料 → {materials.find((m) => m.id === result.material_id)?.name || result.material_id}</div>}
                  {settingDiffs.map((k) => (
                    <div key={k}>· {SETTING_LABELS[k]} → {String(result.settings?.[k])}</div>
                  ))}
                  {result.overrides && (
                    <div>· 工艺参数：更新 {result.overrides.length} 个特征的 overrides</div>
                  )}
                  {result.goto_step && <div>· 跳转到第 {result.goto_step} 步</div>}
                  {!result.machine_id && !result.material_id && !result.settings && !result.overrides && !result.goto_step && (
                    <div className="text-slate-500">没有可应用的更改（可能没理解，换个说法试试）</div>
                  )}
                </div>
              )}
            </div>
          )}
        </div>

        <div className="px-5 py-3 border-t border-slate-200 bg-slate-50 flex items-center justify-end gap-2">
          <button type="button" onClick={onClose} disabled={loading} className="h-8 px-3 rounded-md border border-slate-300 bg-white text-xs text-slate-600 hover:bg-slate-100">
            取消/关闭
          </button>
          <button
            type="button"
            onClick={() => result && onApply(result)}
            disabled={!result || loading || !result.used_live_ai}
            className="h-8 px-3 rounded-md bg-emerald-600 hover:bg-emerald-700 disabled:bg-slate-300 text-white text-xs font-medium"
          >
            应用全局调整
          </button>
        </div>
      </div>
    </dialog>
  );
};
