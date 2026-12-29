import React, { useEffect, useRef, useState } from 'react';
import { AlertTriangle, Bot, CheckCircle2, Loader2, Play, X } from 'lucide-react';
import { runAiAgent } from '../api/client';
import type {
  AgentPlanResponse,
  AgentSettings,
  AIProviderConfig,
  CutAggressiveness,
  MachineOverride,
  MachineProfile,
  OperationOverride,
  PartModel,
  ToolItem,
} from '../types/cnc';

interface AIAgentDialogProps {
  open: boolean;
  onClose: () => void;
  part: PartModel | null;
  machineId: string;
  customMachine?: MachineProfile | null;
  machineOverride?: MachineOverride | null;
  tools: ToolItem[];
  overrides: OperationOverride[];
  cutAggressiveness: CutAggressiveness;
  aiConfig: AIProviderConfig;
  settings: AgentSettings;
  onApply: (result: AgentPlanResponse) => void;
}

/**
 * 多步自主 CNC 工艺 Agent：计划 → 执行 → CAM / 安检复核 → 再修正。
 * 重要：它只生成候选方案，必须由用户点“应用方案”，绝不自动改模型。
 */
export const AIAgentDialog: React.FC<AIAgentDialogProps> = ({
  open,
  onClose,
  part,
  machineId,
  customMachine,
  machineOverride,
  tools,
  overrides,
  cutAggressiveness,
  aiConfig,
  settings,
  onApply,
}) => {
  const dialogRef = useRef<HTMLDialogElement | null>(null);
  const [goal, setGoal] = useState(
    '检查当前方案的刀具、行程和安检问题，自动修正到可以安全导出；必要时调整加工参数。',
  );
  const [maxRounds, setMaxRounds] = useState(3);
  const [loading, setLoading] = useState(false);
  const [result, setResult] = useState<AgentPlanResponse | null>(null);
  const [errorMsg, setErrorMsg] = useState('');
  const [replyText, setReplyText] = useState('');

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

  const runAgent = async (overrideGoal?: string) => {
    const activeGoal = (overrideGoal ?? goal).trim();
    if (!part || loading || !activeGoal) return;
    setLoading(true);
    setResult(null);
    setErrorMsg('');
    try {
      const res = await runAiAgent({
        goal: activeGoal,
        part,
        machine_id: machineId,
        custom_machine: customMachine ?? null,
        machine_override: machineOverride ?? null,
        tools,
        overrides,
        cut_aggressiveness: cutAggressiveness,
        ai_config: aiConfig,
        max_rounds: maxRounds,
        current_settings: settings,
      });
      setResult(res);
    } catch (e) {
      setErrorMsg(String(e));
    } finally {
      setLoading(false);
    }
  };

  const statusClass = (s: string) =>
    s === 'error'
      ? 'border-red-200 bg-red-50 text-red-800'
      : s === 'warn'
        ? 'border-amber-200 bg-amber-50 text-amber-800'
        : 'border-emerald-200 bg-emerald-50 text-emerald-800';

  return (
    <dialog ref={dialogRef} aria-labelledby="ai-agent-title" className="w-[min(720px,94vw)]" onCancel={(e) => { e.preventDefault(); if (!loading) onClose(); }}>
      <div className="flex flex-col max-h-[88vh]">
        <div className="px-5 py-3.5 border-b border-slate-200 flex items-center justify-between bg-slate-50">
          <div className="flex items-start gap-2">
            <Bot className="w-5 h-5 text-blue-600 mt-0.5" />
            <div>
              <h1 id="ai-agent-title" className="text-sm font-semibold text-slate-900">
                AI 多步工艺 Agent · 自主规划 (Beta)
              </h1>
              <p className="text-[11px] text-slate-500 mt-0.5">
                计划 → 修改 → CAM 安检复核 → 再修正，最多 5 轮；只生成候选方案，<strong className="font-semibold text-slate-700">必须由你点击「应用方案」</strong>才会生效。
              </p>
            </div>
          </div>
          <button type="button" onClick={onClose} disabled={loading} aria-label="关闭 Agent" className="p-1.5 rounded-lg text-slate-400 hover:text-slate-700 hover:bg-slate-200/70">
            <X className="w-4 h-4" />
          </button>
        </div>

        <div className="p-5 space-y-3 overflow-y-auto text-xs">
          <label className="block">
            <span className="text-[11px] font-semibold text-slate-700">想让 Agent 达成的目标</span>
            <textarea
              value={goal}
              onChange={(e) => setGoal(e.target.value)}
              rows={3}
              placeholder="例如：把当前方案修到可以导出；或：帮我把这个 Ø3.4 的通孔分成两刀、降低进给并开弹簧光刀"
              className="mt-1 w-full rounded-md border border-slate-300 bg-white p-2 text-xs"
            />
          </label>
          <div className="flex items-center gap-2">
            <span className="text-[11px] text-slate-600">最多轮数</span>
            <select value={maxRounds} onChange={(e) => setMaxRounds(Number(e.target.value))} className="h-7 rounded border border-slate-300 bg-white px-2 text-xs">
              {[1, 2, 3, 4, 5].map((n) => <option key={n} value={n}>{n} 轮</option>)}
            </select>
            <button
              type="button"
              onClick={() => void runAgent()}
              disabled={loading || !part}
              className="ml-auto h-8 px-3 rounded-md bg-blue-700 hover:bg-blue-800 disabled:bg-slate-300 text-white text-xs font-medium inline-flex items-center gap-1.5"
            >
              {loading ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <Play className="w-3.5 h-3.5" />}
              {loading ? 'Agent 正在多步规划…' : '开始自动规划'}
            </button>
          </div>

          {loading && (
            <div className="rounded-md border border-blue-200 bg-blue-50 px-3 py-2 text-[11px] text-blue-800">
              Agent 每轮会读取真实 CAM / 安检结果再决定下一步；最多 {maxRounds} 轮，请勿重复点击（可能 30~120 秒）。
            </div>
          )}
          {errorMsg && (
            <div className="rounded-md border border-red-200 bg-red-50 px-3 py-2 text-[11px] text-red-800">{errorMsg}</div>
          )}

          {result && (
            <div className="space-y-2.5">
              <div className={`rounded-md border px-3 py-2 ${result.can_export ? 'border-emerald-200 bg-emerald-50 text-emerald-900' : 'border-amber-200 bg-amber-50 text-amber-900'}`}>
                <div className="font-semibold flex items-center gap-1.5">
                  {result.can_export ? <CheckCircle2 className="w-3.5 h-3.5" /> : <AlertTriangle className="w-3.5 h-3.5" />}
                  {result.summary}
                </div>
                <div className="text-[11px] opacity-80 mt-1">
                  {result.provider_label} · 已执行 {result.rounds} 轮 · 安检状态：{result.can_export ? '已通过，可安全导出' : '仍有拦截项待人工确认'}
                </div>
                {result.question && (
                  <div className="mt-2 space-y-1.5 border-t border-amber-200/80 pt-2">
                    <div className="text-[11px] font-medium">需要你确认：{result.question}</div>
                    <div className="flex items-center gap-1.5">
                      <input
                        type="text"
                        value={replyText}
                        onChange={(e) => setReplyText(e.target.value)}
                        onKeyDown={(e) => {
                          if (e.key === 'Enter' && replyText.trim()) {
                            const nextGoal = `${goal.trim()}\n补充确认（回答「${result.question}」）：${replyText.trim()}`;
                            setGoal(nextGoal);
                            setReplyText('');
                            void runAgent(nextGoal);
                          }
                        }}
                        placeholder="直接输入你的回答并继续规划..."
                        className="flex-1 h-7 px-2 rounded border border-amber-300 bg-white text-xs text-slate-800"
                      />
                      <button
                        type="button"
                        disabled={!replyText.trim() || loading}
                        onClick={() => {
                          const nextGoal = `${goal.trim()}\n补充确认（回答「${result.question}」）：${replyText.trim()}`;
                          setGoal(nextGoal);
                          setReplyText('');
                          void runAgent(nextGoal);
                        }}
                        className="h-7 px-2.5 rounded bg-amber-600 hover:bg-amber-700 disabled:bg-slate-300 text-white text-[11px] font-medium shrink-0"
                      >
                        回复并续跑
                      </button>
                    </div>
                  </div>
                )}
              </div>

              {result.steps.length > 0 && (
                <div className="space-y-1.5">
                  <div className="text-[11px] font-semibold text-slate-700">执行轨迹</div>
                  {result.steps.map((s) => (
                    <div key={s.index} className={`rounded border px-2.5 py-1.5 text-[11px] ${statusClass(s.status)}`}>
                      <div className="font-semibold">#{s.index} {s.title}</div>
                      <div className="text-[11px] opacity-85">{s.detail || '无修改'} · 动作 {s.actions} 个</div>
                    </div>
                  ))}
                </div>
              )}

              {result.remaining_errors.length > 0 && (
                <div className="rounded border border-red-200 bg-red-50 px-2.5 py-2 text-[11px] text-red-800">
                  <div className="font-semibold">仍未解决（{result.remaining_errors.length}）</div>
                  {result.remaining_errors.slice(0, 6).map((m, i) => <div key={i}>· {m}</div>)}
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
            应用方案（{result ? result.rounds : 0} 轮）
          </button>
        </div>
      </div>
    </dialog>
  );
};
