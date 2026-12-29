import React, { useEffect, useRef, useState } from 'react';
import { AlertTriangle, CheckCircle2, Loader2, Play, Sparkles, Trash2, X } from 'lucide-react';
import { runGlobalCommand } from '../api/client';
import type {
  AgentSettings,
  AIChatTurn,
  AIProviderConfig,
  GlobalCommandResponse,
  GlobalOption,
  MachineProfile,
  OperationOverride,
  OperationPlan,
  PartModel,
  SafetyCheckItem,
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
  safetyChecks?: SafetyCheckItem[];
  operations?: OperationPlan[];
  onApply: (result: GlobalCommandResponse) => void;
}

const EXAMPLES = [
  '把机床换成 Haas VF-2',
  '把材料换成 6061 铝',
  '把整个模型等比例放大两倍',
  '四角加 4 个 Ø6 通孔',
  '加一把 Ø3 4刃铝用立铣刀',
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
  safetyChecks,
  operations,
  onApply,
}) => {
  const dialogRef = useRef<HTMLDialogElement | null>(null);
  const [goal, setGoal] = useState('');
  const [loading, setLoading] = useState(false);
  const [result, setResult] = useState<GlobalCommandResponse | null>(null);
  const [errorMsg, setErrorMsg] = useState('');
  const [history, setHistory] = useState<AIChatTurn[]>([]);
  const goalRef = useRef<HTMLTextAreaElement | null>(null);
  const [mentionMenu, setMentionMenu] = useState<{ start: number; query: string } | null>(null);
  const [mentionIndex, setMentionIndex] = useState(0);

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

  const updateGoalMention = (value: string, caret: number) => {
    setGoal(value);
    const m = value.slice(0, caret).match(/@([^\s@]{0,30})$/);
    if (m) {
      setMentionMenu({ start: caret - m[0].length, query: m[1] });
      setMentionIndex(0);
    } else {
      setMentionMenu(null);
    }
  };

  const applyMention = (insert: string) => {
    if (!mentionMenu) return;
    const end = mentionMenu.start + 1 + mentionMenu.query.length;
    const next = goal.slice(0, mentionMenu.start) + insert + ' ' + goal.slice(end);
    setGoal(next);
    setMentionMenu(null);
    const pos = mentionMenu.start + insert.length + 1;
    requestAnimationFrame(() => {
      const el = goalRef.current;
      if (el) {
        el.focus();
        el.setSelectionRange(pos, pos);
      }
    });
  };

  const run = async () => {
    if (!part || !machine || loading || !goal.trim()) return;
    setLoading(true);
    setResult(null);
    setErrorMsg('');
    const mentionItems: Array<{ kind: 'tool' | 'feature' | 'machine' | 'material'; id: string; label: string }> = [];
    for (const t of tools) {
      if (t.enabled !== false && goal.includes(`@T${t.t_number} ${t.name}`)) {
        mentionItems.push({ kind: 'tool', id: t.id, label: `T${t.t_number} ${t.name}` });
      }
    }
    for (const m of machines) {
      if (goal.includes('@' + m.name)) mentionItems.push({ kind: 'machine', id: m.id, label: m.name });
    }
    for (const m of materials) {
      if (goal.includes('@' + m.name)) mentionItems.push({ kind: 'material', id: m.id, label: m.name });
    }
    for (const f of (part?.features ?? [])) {
      if (goal.includes('@' + f.name)) mentionItems.push({ kind: 'feature', id: f.id, label: f.name });
    }
    try {
      const compactSafety = (safetyChecks ?? []).slice(0, 20).map((s) => ({
        title: s.title,
        status: s.status,
        detail: s.detail,
        suggestion: s.suggestion,
      }));
      const compactOps = (operations ?? []).slice(0, 25).map((op) => ({
        order: op.order,
        op_label: op.op_label,
        feature_name: op.feature_name,
        tool_name: op.tool_name,
        status: op.status,
        skipped: Boolean(op.skipped),
        skip_reason: op.skip_reason ?? '',
        load_percent: op.load_percent,
        estimated_seconds: op.estimated_seconds,
      }));
      const userText = goal.trim();
      const res = await runGlobalCommand({
        goal: userText,
        part,
        machine,
        machines,
        materials,
        tools,
        overrides,
        settings,
        ai_config: aiConfig,
        mentions: mentionItems,
        chat_history: history.slice(-12),
        safety_checks: compactSafety,
        operations_summary: compactOps,
      });
      setResult(res);
      if (res.used_live_ai) {
        setHistory((prev) => [
          ...prev.slice(-10),
          { role: 'user', content: userText },
          { role: 'assistant', content: res.summary },
        ]);
      }
    } catch (e) {
      setErrorMsg(String(e));
    } finally {
      setLoading(false);
    }
  };

  const mentionOptions: Array<{ key: string; insert: string; label: string; hint: string }> = [];
  if (mentionMenu) {
    const mq = mentionMenu.query.toLowerCase();
    for (const t of tools.filter((t) => t.enabled !== false).slice(0, 5)) {
      const lbl = `T${t.t_number} · ${t.name}`;
      if (!mq || `${lbl} ${t.diameter}`.toLowerCase().includes(mq)) {
        mentionOptions.push({ key: 'tool-' + t.id, insert: `@T${t.t_number} ${t.name}`, label: lbl, hint: '刀具 Ø' + t.diameter + 'mm' });
      }
    }
    for (const m of machines.slice(0, 5)) {
      if (!mq || m.name.toLowerCase().includes(mq)) {
        mentionOptions.push({ key: 'machine-' + m.id, insert: '@' + m.name, label: m.name, hint: '机床' });
      }
    }
    for (const m of materials.slice(0, 5)) {
      if (!mq || m.name.toLowerCase().includes(mq)) {
        mentionOptions.push({ key: 'material-' + m.id, insert: '@' + m.name, label: m.name, hint: '材料' });
      }
    }
    for (const f of (part?.features ?? []).slice(0, 5)) {
      if (!mq || f.name.toLowerCase().includes(mq)) {
        mentionOptions.push({ key: 'feature-' + f.id, insert: '@' + f.name, label: f.name, hint: '特征' });
      }
    }
  }

  const settingDiffs = result?.settings
    ? (Object.keys(SETTING_LABELS) as (keyof AgentSettings)[]).filter(
        (k) => result.settings && result.settings[k] !== settings[k],
      )
    : [];

  const hasApplicableChanges = Boolean(
    result &&
      result.used_live_ai &&
      (result.machine_id ||
        result.material_id ||
        result.scale_factor ||
        result.updated_part ||
        result.updated_tools ||
        result.settings ||
        result.overrides ||
        result.goto_step ||
        (result.undo_steps ?? 0) > 0 ||
        (result.redo_steps ?? 0) > 0 ||
        result.export_action ||
        (result.applied_notes?.length ?? 0) > 0),
  );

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
          <div className="relative">
            <textarea
              ref={goalRef}
              value={goal}
              onChange={(e) => updateGoalMention(e.target.value, e.target.selectionStart)}
              onBlur={() => setMentionMenu(null)}
              onKeyDown={(e) => {
                if (mentionMenu && mentionOptions.length > 0) {
                  if (e.key === 'ArrowDown') {
                    e.preventDefault();
                    setMentionIndex((i) => (i + 1) % mentionOptions.length);
                    return;
                  }
                  if (e.key === 'ArrowUp') {
                    e.preventDefault();
                    setMentionIndex((i) => (i - 1 + mentionOptions.length) % mentionOptions.length);
                    return;
                  }
                  if (e.key === 'Escape') {
                    e.preventDefault();
                    setMentionMenu(null);
                    return;
                  }
                  if (e.key === 'Enter' && !e.shiftKey && !e.nativeEvent.isComposing) {
                    e.preventDefault();
                    applyMention(mentionOptions[Math.min(mentionIndex, mentionOptions.length - 1)].insert);
                    return;
                  }
                }
                if (e.key === 'Enter' && !e.shiftKey && !e.nativeEvent.isComposing) {
                  e.preventDefault();
                  void run();
                }
              }}
              rows={2}
              placeholder="例如：把机床换成 Haas VF-2 / 打开高速平滑 / 所有孔转速 1500 / 通槽两端延伸 5mm；输入 @ 可引用刀具、特征、机床、材料"
              className="w-full rounded-md border border-slate-300 bg-white p-2 text-xs"
            />
            {mentionMenu && mentionOptions.length > 0 && (
              <div className="absolute left-0 right-0 bottom-full mb-1 z-40 max-h-60 overflow-y-auto rounded-lg border border-[#cbd5e1] bg-white shadow-xl p-1.5">
                <div className="px-1.5 pb-1 text-[11px] text-slate-400">
                  输入 @ 引用：刀具 / 特征 / 机床 / 材料（可重复 @ 引用多个）
                </div>
                {mentionOptions.map((opt, oi) => (
                  <button key={opt.key} type="button"
                    onMouseDown={(e) => e.preventDefault()}
                    onClick={() => applyMention(opt.insert)}
                    className={`w-full text-left px-2 py-1 rounded flex items-center gap-2 ${
                      oi === mentionIndex ? 'bg-violet-100 text-violet-900' : 'hover:bg-slate-50 text-slate-800'
                    }`}
                  >
                    <span className="text-[11.5px] font-medium truncate">{opt.label}</span>
                    <span className="ml-auto text-[11px] text-slate-400 shrink-0">{opt.hint}</span>
                  </button>
                ))}
              </div>
            )}
            {mentionMenu && mentionOptions.length === 0 && (
              <div className="absolute left-0 right-0 bottom-full mb-1 z-40 rounded-lg border border-[#cbd5e1] bg-white shadow-xl px-3 py-2 text-[11px] text-slate-400">
                没有匹配项：可以 @ 刀具、特征、机床或材料
              </div>
            )}
          </div>
          <div className="flex flex-wrap gap-1.5">
            {EXAMPLES.map((ex) => (
              <button
                key={ex}
                type="button"
                onClick={() => setGoal(ex)}
                className="px-2 py-0.5 rounded-full border border-slate-200 bg-slate-50 hover:bg-slate-100 text-[11px] text-slate-600"
              >
                {ex}
              </button>
            ))}
          </div>
          <div className="flex items-center gap-2">
            <span className="text-[11px] text-slate-400">
              刀具: {tools.filter((t) => t.enabled !== false).slice(0, 5).map((t) => 'T' + t.t_number + ' Ø' + t.diameter).join(' · ')}
            </span>
            {history.length > 0 && (
              <button
                type="button"
                onClick={() => setHistory([])}
                className="h-7 px-2 rounded-md border border-slate-200 bg-white hover:bg-slate-100 text-[11px] text-slate-500 inline-flex items-center gap-1"
                title="清空多轮对话记忆"
              >
                <Trash2 className="w-3 h-3" />
                清空记忆 ({Math.floor(history.length / 2)})
              </button>
            )}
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
                {result.provider_label && <div className="text-[11px] opacity-75 mt-0.5">{result.provider_label}</div>}
              </div>
              {(result.warnings ?? []).length > 0 && (
                <div className="rounded-md border border-red-300 bg-red-50 px-3 py-2 text-[11px] text-red-900 space-y-1">
                  <div className="font-semibold flex items-center gap-1.5">
                    <AlertTriangle className="w-3.5 h-3.5 text-red-600 shrink-0" />
                    应用前行程/安全预警
                  </div>
                  {(result.warnings ?? []).map((w, idx) => (
                    <div key={`warn-${idx}`}>· {w}</div>
                  ))}
                </div>
              )}
              {result.used_live_ai && (
                <div className="rounded-md border border-slate-200 bg-slate-50 px-3 py-2 text-[11px] text-slate-700 space-y-1">
                  <div className="font-semibold text-slate-800">将应用的更改</div>
                  {result.machine_id && <div>· 机床 → {machines.find((m) => m.id === result.machine_id)?.name || result.machine_id}</div>}
                  {result.material_id && <div>· 材料 → {materials.find((m) => m.id === result.material_id)?.name || result.material_id}</div>}
                  {result.scale_factor && <div>· 模型等比缩放 → ×{result.scale_factor}（含全部特征/孔径/深度/圆角/草图）</div>}
                  {(result.part_notes ?? []).map((n, idx) => (
                    <div key={`pn-${idx}`}>· {n}</div>
                  ))}
                  {(result.tool_notes ?? []).map((n, idx) => (
                    <div key={`tn-${idx}`}>· {n}</div>
                  ))}
                  {(result.applied_notes ?? []).map((n, idx) => (
                    <div key={`an-${idx}`}>· {n}</div>
                  ))}
                  {settingDiffs.map((k) => (
                    <div key={k}>· {SETTING_LABELS[k]} → {String(result.settings?.[k])}</div>
                  ))}
                  {result.overrides && (
                    <div>· 工艺参数：更新 {result.overrides.length} 个特征的 overrides</div>
                  )}
                  {(result.undo_steps ?? 0) > 0 && <div>· 撤销最近 {result.undo_steps} 步建模操作</div>}
                  {(result.redo_steps ?? 0) > 0 && <div>· 重做 {result.redo_steps} 步建模操作</div>}
                  {result.export_action === 'step' && <div>· 立即导出 STEP 3D 模型</div>}
                  {result.export_action === 'gcode' && <div>· 跳转至「导出 G 代码」步骤</div>}
                  {result.goto_step && <div>· 跳转到第 {result.goto_step} 步</div>}
                  {!hasApplicableChanges && (
                    <div className="text-slate-500">没有可应用的更改（可能为纯问答解释，或需要换个说法）</div>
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
            disabled={!hasApplicableChanges || loading}
            className="h-8 px-3 rounded-md bg-emerald-600 hover:bg-emerald-700 disabled:bg-slate-300 text-white text-xs font-medium"
          >
            应用全局调整
          </button>
        </div>
      </div>
    </dialog>
  );
};
