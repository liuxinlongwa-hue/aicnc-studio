import React, { useEffect, useRef, useState } from 'react';
import { CheckCircle2, Loader2, PlugZap, ShieldCheck, X, XCircle } from 'lucide-react';
import type { AIProviderConfig, ServerAIStatus } from '../types/cnc';
import { testAIConnection } from '../api/client';

interface AISettingsDialogProps {
  open: boolean;
  config: AIProviderConfig;
  serverAIStatus: ServerAIStatus | null;
  onClose: () => void;
  onSave: (cfg: AIProviderConfig) => void;
}

const PROVIDER_PRESETS: Record<
  AIProviderConfig['provider'],
  { label: string; baseUrl: string; model: string; hint: string }
> = {
  deepseek: {
    label: 'DeepSeek（推荐）',
    baseUrl: 'https://api.deepseek.com',
    model: 'deepseek-flash',
    hint: 'DeepSeek-V4.1-Flash 原生统一支持「图纸识图 + 工艺审查 + 官方 JSON 输出」，单一模型搞定全流程。',
  },
  openai: {
    label: 'OpenAI',
    baseUrl: 'https://api.openai.com/v1',
    model: 'gpt-4o',
    hint: '统一多模态模型，同时负责图纸识别与 3D 部位审查修改。',
  },
  qwen: {
    label: '通义千问 (Qwen)',
    baseUrl: 'https://dashscope.aliyuncs.com/compatible-mode/v1',
    model: 'qwen-vl-max',
    hint: '阿里云百炼 OpenAI 兼容接口，原生支持中文图纸识别与工艺问答。',
  },
  zhipu: {
    label: '智谱 GLM',
    baseUrl: 'https://open.bigmodel.cn/api/paas/v4',
    model: 'glm-4v-plus',
    hint: '智谱统一多模态接口。',
  },
  ollama: {
    label: '本地 Ollama',
    baseUrl: 'http://127.0.0.1:11434/v1',
    model: 'qwen2.5vl:7b',
    hint: '本机/局域网离线部署，无需 API Key，保护车间图纸隐私。',
  },
  custom: {
    label: '自定义兼容接口',
    baseUrl: '',
    model: '',
    hint: '支持任意兼容 OpenAI Chat Completions 协议的多模态模型服务。',
  },
};

export const AISettingsDialog: React.FC<AISettingsDialogProps> = ({
  open,
  config,
  serverAIStatus,
  onClose,
  onSave,
}) => {
  const dialogRef = useRef<HTMLDialogElement | null>(null);
  const [draft, setDraft] = useState<AIProviderConfig>(config);
  const [testing, setTesting] = useState(false);
  const [testRes, setTestRes] = useState<{ ok: boolean; message: string; latency_ms: number } | null>(null);

  useEffect(() => {
    setDraft(config);
    setTestRes(null);
  }, [config, open]);

  useEffect(() => {
    const dlg = dialogRef.current;
    if (!dlg) return;
    if (open && !dlg.open) {
      dlg.showModal();
    } else if (!open && dlg.open) {
      dlg.close();
    }
  }, [open]);

  const handleProviderPick = (p: AIProviderConfig['provider']) => {
    const preset = PROVIDER_PRESETS[p];
    setDraft((prev) => ({
      ...prev,
      provider: p,
      base_url: preset.baseUrl || prev.base_url,
      model: preset.model || prev.model,
    }));
    setTestRes(null);
  };

  const handleTest = async () => {
    setTesting(true);
    setTestRes(null);
    try {
      const res = await testAIConnection(draft);
      setTestRes(res);
    } catch (e) {
      setTestRes({ ok: false, message: String(e), latency_ms: 0 });
    } finally {
      setTesting(false);
    }
  };

  const usingServerKey =
    !draft.api_key &&
    Boolean(serverAIStatus?.server_configured) &&
    serverAIStatus?.provider === draft.provider;

  return (
    <dialog
      ref={dialogRef}
      aria-labelledby="ai-settings-title"
      onCancel={(e) => {
        e.preventDefault();
        onClose();
      }}
      className="w-[min(520px,94vw)]"
    >
      <div className="flex flex-col max-h-[86vh]">
        <div className="px-5 py-3.5 border-b border-slate-200 flex items-center justify-between bg-slate-50">
          <div>
            <h1 id="ai-settings-title" className="text-sm font-semibold text-slate-900">
              统一多模态 AI 接口配置
            </h1>
            <p className="text-[11px] text-slate-500 mt-0.5">
              单一模型统一处理「草图/图纸识图建模」与「3D 部位工艺审查修改」，无需拆分配置。
            </p>
          </div>
          <button
            type="button"
            onClick={onClose}
            aria-label="关闭设置"
            className="p-1.5 rounded-lg text-slate-400 hover:text-slate-700 hover:bg-slate-200/70"
          >
            <X className="w-4 h-4" />
          </button>
        </div>

        <div className="p-5 overflow-y-auto space-y-4 text-xs">
          {/* 后端已安全托管 Key 提示 */}
          {usingServerKey && serverAIStatus && (
            <div className="rounded-lg border border-emerald-200 bg-emerald-50/80 px-3 py-2.5 flex items-start gap-2 text-emerald-900">
              <ShieldCheck className="w-4 h-4 text-emerald-600 shrink-0 mt-0.5" />
              <div className="text-[11px] leading-relaxed">
                <strong>后端已接入您的 DeepSeek API Key</strong>（<code className="font-mono">{serverAIStatus.masked_key}</code>），默认使用原生多模态模型 <code className="font-mono font-semibold">{serverAIStatus.model}</code>。下方 API Key 留空即直接安全使用后端托管密钥，也可填新 Key 覆盖。
              </div>
            </div>
          )}

          {/* 厂商快选 */}
          <div>
            <div className="font-semibold text-slate-700 mb-1.5">选择 AI 服务商</div>
            <div className="grid grid-cols-3 gap-1.5">
              {(Object.keys(PROVIDER_PRESETS) as Array<AIProviderConfig['provider']>).map((key) => (
                <button
                  key={key}
                  type="button"
                  onClick={() => handleProviderPick(key)}
                  className={`px-2.5 py-2 rounded-lg border text-xs font-medium transition-colors ${
                    draft.provider === key
                      ? 'border-blue-600 bg-blue-50 text-blue-900'
                      : 'border-slate-200 bg-white text-slate-700 hover:bg-slate-50'
                  }`}
                >
                  {PROVIDER_PRESETS[key].label}
                </button>
              ))}
            </div>
            <p className="mt-1.5 text-[11px] text-slate-500 leading-relaxed">
              {PROVIDER_PRESETS[draft.provider].hint}
            </p>
          </div>

          {/* 统一单模型表单 */}
          <div className="rounded-xl border border-slate-200 p-3.5 space-y-2.5 bg-slate-50/50">
            <div className="font-semibold text-slate-800">模型连接参数（支持图片 + 文本 + 严格 JSON）</div>
            <label className="block">
              <span className="text-[11px] text-slate-500">API 地址（Base URL）</span>
              <input
                type="text"
                value={draft.base_url}
                onChange={(e) => setDraft({ ...draft, base_url: e.target.value })}
                placeholder="https://api.deepseek.com"
                className="mt-0.5 w-full h-8 px-2.5 rounded-md border border-slate-300 bg-white font-mono text-xs"
              />
            </label>
            <div className="grid grid-cols-2 gap-2">
              <label>
                <span className="text-[11px] text-slate-500">统一多模态模型名</span>
                <input
                  type="text"
                  value={draft.model}
                  onChange={(e) => setDraft({ ...draft, model: e.target.value })}
                  placeholder="deepseek-flash"
                  className="mt-0.5 w-full h-8 px-2.5 rounded-md border border-slate-300 bg-white font-mono text-xs"
                />
              </label>
              <label>
                <span className="text-[11px] text-slate-500">API Key（可选覆盖）</span>
                <input
                  type="password"
                  value={draft.api_key}
                  onChange={(e) => setDraft({ ...draft, api_key: e.target.value })}
                  placeholder={usingServerKey ? '已使用后端 .env 密钥' : 'sk-...'}
                  className="mt-0.5 w-full h-8 px-2.5 rounded-md border border-slate-300 bg-white font-mono text-xs"
                />
              </label>
            </div>
            <label className="block">
              <span className="text-[11px] text-slate-500">思考深度（DeepSeek reasoning_effort，默认高）</span>
              <select
                value={draft.reasoning_effort ?? 'high'}
                onChange={(e) =>
                  setDraft({ ...draft, reasoning_effort: e.target.value as AIProviderConfig['reasoning_effort'] })
                }
                className="mt-0.5 w-full h-8 px-2.5 rounded-md border border-slate-300 bg-white text-xs"
              >
                <option value="high">高（默认 · 思考更充分，响应略慢）</option>
                <option value="medium">中</option>
                <option value="low">低（快，但更易犯低级错误）</option>
              </select>
              <span className="mt-1 block text-[10px] text-slate-500">
                默认 high，避免为提速把几何理解降智；仅 DeepSeek 系列会随请求发送该参数。
              </span>
            </label>
          </div>

          {testRes && (
            <div
              className={`rounded-lg border px-3 py-2 flex items-center gap-2 text-xs ${
                testRes.ok
                  ? 'bg-emerald-50 border-emerald-200 text-emerald-900'
                  : 'bg-red-50 border-red-200 text-red-900'
              }`}
            >
              {testRes.ok ? (
                <CheckCircle2 className="w-4 h-4 text-emerald-600 shrink-0" />
              ) : (
                <XCircle className="w-4 h-4 text-red-600 shrink-0" />
              )}
              <span>
                {testRes.message} {testRes.latency_ms > 0 ? `(${testRes.latency_ms}ms)` : ''}
              </span>
            </div>
          )}
        </div>

        <div className="px-5 py-3 border-t border-slate-200 bg-slate-50 flex items-center justify-between">
          <button
            type="button"
            onClick={handleTest}
            disabled={testing}
            className="h-8 px-3 rounded-lg border border-slate-300 bg-white hover:bg-slate-100 text-xs font-medium text-slate-700 flex items-center gap-1.5"
          >
            {testing ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <PlugZap className="w-3.5 h-3.5" />}
            测试连接
          </button>
          <div className="flex items-center gap-2">
            <button
              type="button"
              onClick={onClose}
              className="h-8 px-3 rounded-lg border border-slate-200 bg-white hover:bg-slate-50 text-xs text-slate-700"
            >
              取消
            </button>
            <button
              type="button"
              onClick={() => {
                onSave(draft);
                onClose();
              }}
              className="h-8 px-4 rounded-lg bg-blue-700 hover:bg-blue-800 text-white text-xs font-semibold"
            >
              保存配置
            </button>
          </div>
        </div>
      </div>
    </dialog>
  );
};
