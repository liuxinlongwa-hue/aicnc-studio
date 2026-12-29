import appPkg from '../../package.json';
import React, { useEffect, useRef, useState } from 'react';
import {
  Bot,
  Box,
  ChevronDown,
  Cpu,
  Download,
  FileCode2,
  FilePlus2,
  FolderOpen,
  HelpCircle,
  Play,
  Redo2,
  Save,
  Sliders,
  Sparkles,
  Undo2,
  Wrench,
} from 'lucide-react';
import type { AIProviderConfig, ServerAIStatus } from '../types/cnc';

export interface StepDef {
  num: number;
  title: string;
  shortDesc: string;
}

export const STEPS: StepDef[] = [
  { num: 1, title: '建模与雕刻', shortDesc: '大白话建模、识图、导入STEP与雕刻' },
  { num: 2, title: '机床与毛坯', shortDesc: '选三菱/FluidNC、主轴功率与装夹禁区' },
  { num: 3, title: '工艺与刀路', shortDesc: '顺逆铣、摆线铣槽、螺旋扩铣与查刀' },
  { num: 4, title: '仿真与体检', shortDesc: '3D 实时切削仿真、DRO 与安全体检' },
  { num: 5, title: 'G代码导出', shortDesc: '原生G02/G03、G68旋转与装夹作业单' },
];

const TAB_ICONS: Record<number, React.ComponentType<{ className?: string }>> = {
  1: Sparkles,
  2: Box,
  3: Sliders,
  4: Play,
  5: FileCode2,
};

interface TopStepperBarProps {
  partName: string;
  cadKernelName?: string;
  currentStep: number;
  onSelectStep: (step: number) => void;
  aiConfig: AIProviderConfig;
  serverAIStatus: ServerAIStatus | null;
  toolCount: number;
  enabledToolCount?: number;
  onResetBlank: () => void;
  onSaveProject?: () => void;
  onLoadProject?: (file: File) => void;
  hasUnsavedChanges?: boolean;
  onExportStep: () => void;
  canUndo?: boolean;
  canRedo?: boolean;
  onUndo?: () => void;
  onRedo?: () => void;
  onOpenTools: () => void;
  onOpenAI: () => void;
  onOpenAgent?: () => void;
  onOpenGlobalAI?: () => void;
  onStartTour: () => void;
  /** 各步骤语义状态点：ok=完成/通过、warn=有提醒、error=有错误 */
  stepStatus?: Record<number, 'ok' | 'warn' | 'error' | undefined>;
}

/**
 * 成熟桌面工业 CAD/CAM 风格深石墨顶栏（对标 Fusion 360 / Bambu Studio）：
 * 克制深色工作站外壳 + 底部激活下划线阶段标签 + 高精度状态灯。
 */
export const TopStepperBar: React.FC<TopStepperBarProps> = React.memo(({
  partName,
  cadKernelName,
  currentStep,
  onSelectStep,
  aiConfig,
  serverAIStatus,
  toolCount,
  enabledToolCount,
  onResetBlank,
  onSaveProject,
  onLoadProject,
  hasUnsavedChanges = false,
  onExportStep,
  canUndo = false,
  canRedo = false,
  onUndo,
  onRedo,
  onOpenTools,
  onOpenAI,
  onOpenAgent,
  onOpenGlobalAI,
  onStartTour,
  stepStatus,
}) => {
  const projectFileRef = useRef<HTMLInputElement | null>(null);
  const headerRef = useRef<HTMLElement | null>(null);
  const [openMenu, setOpenMenu] = useState<'file' | 'ai' | null>(null);
  const aiConfigured = Boolean(
    aiConfig.api_key ||
      aiConfig.provider === 'ollama' ||
      (serverAIStatus?.server_configured && serverAIStatus.provider === aiConfig.provider),
  );

  useEffect(() => {
    if (!openMenu) return;
    const onDown = (e: MouseEvent) => {
      if (headerRef.current && !headerRef.current.contains(e.target as Node)) {
        setOpenMenu(null);
      }
    };
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') setOpenMenu(null);
    };
    window.addEventListener('mousedown', onDown);
    window.addEventListener('keydown', onKey);
    return () => {
      window.removeEventListener('mousedown', onDown);
      window.removeEventListener('keydown', onKey);
    };
  }, [openMenu]);

  return (
    <header ref={headerRef} className="h-11 shrink-0 bg-[#181b20] text-slate-200 border-b border-[#2b303a] px-3 flex items-center justify-between gap-3 select-none z-20">
      {/* 左侧：Logo + 文件▾ 下拉菜单 + 撤销/重做 */}
      <div className="flex items-center gap-2 min-w-0 shrink-0">
        <div className="flex items-center gap-2">
          <div className="w-6 h-6 rounded bg-[#2563eb] text-white flex items-center justify-center num-mono text-[11px] font-bold tracking-tighter shadow-inner">
            NC
          </div>
          <span className="text-[13px] font-semibold text-white tracking-tight hidden xl:inline">
            智铣工坊
          </span>
          <span className="text-[11px] text-slate-400 num-mono hidden xl:inline" title="前端构建版本（硬刷新后应变化）">v{appPkg.version}</span>
        </div>

        <div className="h-4 w-px bg-[#2f3540]" />

        <div className="relative flex items-center gap-1">
          <button
            type="button"
            onClick={() => setOpenMenu((m) => (m === 'file' ? null : 'file'))}
            aria-haspopup="menu"
            aria-expanded={openMenu === 'file'}
            className={`h-7 px-2.5 rounded text-xs inline-flex items-center gap-1 transition-colors ${
              openMenu === 'file'
                ? 'bg-[#2c3340] text-white'
                : 'text-slate-200 hover:bg-[#262b34] hover:text-white'
            }`}
          >
            <span>文件</span>
            {hasUnsavedChanges && (
              <span className="w-1.5 h-1.5 rounded-full bg-amber-400 shrink-0" title="有未保存的更改" />
            )}
            <ChevronDown className="w-3 h-3 text-slate-400" />
          </button>
          {onLoadProject && (
            <input
              ref={projectFileRef}
              type="file"
              accept=".json,.aicnc.json"
              className="hidden"
              onChange={(e) => {
                const f = e.target.files?.[0];
                if (f) onLoadProject(f);
                e.target.value = '';
              }}
            />
          )}
          {openMenu === 'file' && (
            <div
              role="menu"
              className="absolute left-0 top-9 w-52 rounded-lg bg-[#20252d] border border-[#343c4a] shadow-2xl py-1 z-50 text-xs text-slate-200"
            >
              <button
                type="button"
                role="menuitem"
                onClick={() => {
                  setOpenMenu(null);
                  onResetBlank();
                }}
                className="w-full px-3 py-1.5 text-left hover:bg-[#2d3543] flex items-center gap-2 transition-colors"
              >
                <FilePlus2 className="w-3.5 h-3.5 text-slate-400" />
                <span>新建空白工程</span>
              </button>
              {onLoadProject && (
                <button
                  type="button"
                  role="menuitem"
                  onClick={() => {
                    setOpenMenu(null);
                    projectFileRef.current?.click();
                  }}
                  className="w-full px-3 py-1.5 text-left hover:bg-[#2d3543] flex items-center gap-2 transition-colors"
                >
                  <FolderOpen className="w-3.5 h-3.5 text-slate-400" />
                  <span>打开工程 (.aicnc.json)</span>
                </button>
              )}
              {onSaveProject && (
                <button
                  type="button"
                  role="menuitem"
                  onClick={() => {
                    setOpenMenu(null);
                    onSaveProject();
                  }}
                  className="w-full px-3 py-1.5 text-left hover:bg-[#2d3543] flex items-center justify-between transition-colors"
                >
                  <span className="inline-flex items-center gap-2">
                    <Save className="w-3.5 h-3.5 text-slate-400" />
                    <span>保存工程</span>
                  </span>
                  <span className="text-[11px] text-slate-400 num-mono">⌘S</span>
                </button>
              )}
              <div className="my-1 border-t border-[#303846]" />
              <button
                type="button"
                role="menuitem"
                onClick={() => {
                  setOpenMenu(null);
                  onExportStep();
                }}
                className="w-full px-3 py-1.5 text-left hover:bg-[#2d3543] flex items-center gap-2 transition-colors"
              >
                <Download className="w-3.5 h-3.5 text-slate-400" />
                <span>导出 .STEP 3D 模型</span>
              </button>
            </div>
          )}

          {(onUndo || onRedo) && (
            <div className="flex items-center gap-0.5 pl-1 border-l border-[#2f3540] ml-0.5">
              <button
                type="button"
                disabled={!canUndo}
                onClick={onUndo}
                title="撤销上一步 (⌘Z / Ctrl+Z)"
                aria-label="撤销"
                className="h-7 w-7 rounded hover:bg-[#262b34] disabled:opacity-30 text-slate-300 hover:text-white flex items-center justify-center transition-colors"
              >
                <Undo2 className="w-3.5 h-3.5" />
              </button>
              <button
                type="button"
                disabled={!canRedo}
                onClick={onRedo}
                title="重做 (⇧⌘Z / Ctrl+Y)"
                aria-label="重做"
                className="h-7 w-7 rounded hover:bg-[#262b34] disabled:opacity-30 text-slate-300 hover:text-white flex items-center justify-center transition-colors"
              >
                <Redo2 className="w-3.5 h-3.5" />
              </button>
            </div>
          )}
        </div>

        <div className="hidden 2xl:flex items-center gap-1.5 pl-1 text-[11px] text-slate-400 max-w-[180px] truncate">
          <span className="truncate">{partName}</span>
        </div>
      </div>

      {/* 中央：自由切换工作台标签（点哪个切哪个，不再强制上一步/下一步） */}
      <nav
        id="tour-stepper"
        aria-label="工作台功能标签"
        className="flex items-stretch h-full gap-0.5 overflow-x-auto"
      >
        {STEPS.map((st) => {
          const isActive = st.num === currentStep;
          const Icon = TAB_ICONS[st.num] ?? Sparkles;
          return (
            <button
              key={st.num}
              type="button"
              onClick={() => onSelectStep(st.num)}
              title={`${st.title}：${st.shortDesc}（可随时直接点击切换）`}
              className={`relative px-3 h-full flex items-center gap-1.5 text-xs transition-colors whitespace-nowrap ${
                isActive
                  ? 'text-white font-medium bg-[#222730]'
                  : 'text-slate-400 hover:text-slate-100 hover:bg-[#1f242c]'
              }`}
            >
              <span
                className={`inline-flex items-center justify-center w-4 h-4 rounded-full text-[10px] font-semibold shrink-0 ${
                  isActive ? 'bg-[#3b82f6] text-white' : 'bg-[#2a313d] text-slate-400'
                }`}
              >
                {st.num}
              </span>
              <Icon className={`w-3.5 h-3.5 shrink-0 ${isActive ? 'text-[#3b82f6]' : 'text-slate-400'}`} />
              <span>{st.title}</span>
              {stepStatus?.[st.num] && (
                <span
                  className={`w-1.5 h-1.5 rounded-full shrink-0 ${
                    stepStatus[st.num] === 'error'
                      ? 'bg-red-500'
                      : stepStatus[st.num] === 'warn'
                        ? 'bg-amber-400'
                        : 'bg-emerald-400'
                  }`}
                  title={
                    stepStatus[st.num] === 'error'
                      ? '该步骤存在阻断错误，建议先处理'
                      : stepStatus[st.num] === 'warn'
                        ? '该步骤有提醒项待留意'
                        : '该步骤已就绪'
                  }
                />
              )}
              {isActive && (
                <span className="absolute bottom-0 inset-x-0 h-[2px] bg-[#3b82f6]" />
              )}
            </button>
          );
        })}
      </nav>

      {/* 右侧：刀库、AI 模型与帮助（已移除开发者向的 OCP 8.0 常驻徽标，保持顶栏简约） */}
      <div className="flex items-center gap-1.5 shrink-0">
        {cadKernelName ? null : null}

        <button
          id="tour-tool-btn"
          type="button"
          onClick={onOpenTools}
          title="管理实体刀库（铣刀、麻花钻、V型雕刻尖刀、球头浮雕刀）"
          className="h-7 px-2.5 rounded bg-[#232832] hover:bg-[#2c3340] border border-[#323947] text-[11px] font-medium text-slate-200 inline-flex items-center gap-1.5 transition-colors"
        >
          <Wrench className="w-3 h-3 text-slate-400" />
          <span>刀库</span>
          <span className="num-mono text-[11px] text-slate-400">
            {enabledToolCount != null && enabledToolCount < toolCount
              ? `${enabledToolCount}/${toolCount}`
              : toolCount}
          </span>
        </button>

        <div className="relative">
          <button
            id="tour-ai-settings-btn"
            type="button"
            onClick={() => setOpenMenu((m) => (m === 'ai' ? null : 'ai'))}
            aria-haspopup="menu"
            aria-expanded={openMenu === 'ai'}
            title="AI 助手、工艺审查与模型设置"
            className={`h-7 px-2.5 rounded border text-xs font-medium inline-flex items-center gap-1.5 transition-colors ${
              openMenu === 'ai'
                ? 'bg-[#2c3340] border-[#424d60] text-white'
                : 'bg-[#232832] hover:bg-[#2c3340] border-[#323947] text-slate-200'
            }`}
          >
            <Sparkles className="w-3 h-3 text-slate-400" />
            <span>AI</span>
            <span
              className={`w-1.5 h-1.5 rounded-full ${
                aiConfigured ? 'bg-emerald-400' : 'bg-amber-400'
              }`}
            />
            <ChevronDown className="w-3 h-3 text-slate-400" />
          </button>
          {openMenu === 'ai' && (
            <div
              role="menu"
              className="absolute right-0 top-9 w-56 rounded-lg bg-[#20252d] border border-[#343c4a] shadow-2xl py-1 z-50 text-xs text-slate-200"
            >
              {onOpenGlobalAI && (
                <button
                  type="button"
                  role="menuitem"
                  onClick={() => {
                    setOpenMenu(null);
                    onOpenGlobalAI();
                  }}
                  className="w-full px-3 py-1.5 text-left hover:bg-[#2d3543] flex items-center gap-2 transition-colors"
                >
                  <Sparkles className="w-3.5 h-3.5 text-slate-400" />
                  <span>全局 AI 助手</span>
                </button>
              )}
              {onOpenAgent && (
                <button
                  type="button"
                  role="menuitem"
                  onClick={() => {
                    setOpenMenu(null);
                    onOpenAgent();
                  }}
                  className="w-full px-3 py-1.5 text-left hover:bg-[#2d3543] flex items-center gap-2 transition-colors"
                >
                  <Bot className="w-3.5 h-3.5 text-slate-400" />
                  <span>AI 多步工艺审查</span>
                </button>
              )}
              <div className="my-1 border-t border-[#303846]" />
              <button
                type="button"
                role="menuitem"
                onClick={() => {
                  setOpenMenu(null);
                  onOpenAI();
                }}
                className="w-full px-3 py-1.5 text-left hover:bg-[#2d3543] flex items-center justify-between gap-2 transition-colors"
              >
                <span className="inline-flex items-center gap-2 truncate">
                  <Cpu className="w-3.5 h-3.5 text-slate-400 shrink-0" />
                  <span className="truncate">模型设置</span>
                </span>
                <span className="text-[11px] text-slate-400 truncate max-w-[96px]">
                  {aiConfig.model || '未配置'}
                </span>
              </button>
            </div>
          )}
        </div>

        <button
          type="button"
          onClick={onStartTour}
          title="新手操作引导"
          className="h-7 w-7 rounded bg-[#232832] hover:bg-[#2c3340] border border-[#323947] text-slate-300 hover:text-white inline-flex items-center justify-center transition-colors"
        >
          <HelpCircle className="w-3.5 h-3.5" />
        </button>
      </div>
    </header>
  );
});
