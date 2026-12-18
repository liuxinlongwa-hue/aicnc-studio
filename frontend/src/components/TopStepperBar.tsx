import appPkg from '../../package.json';
import React, { useRef } from 'react';
import {
  Bot,
  Box,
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
}) => {
  const projectFileRef = useRef<HTMLInputElement | null>(null);
  const aiConfigured = Boolean(
    aiConfig.api_key ||
      aiConfig.provider === 'ollama' ||
      (serverAIStatus?.server_configured && serverAIStatus.provider === aiConfig.provider),
  );

  return (
    <header className="h-11 shrink-0 bg-[#181b20] text-slate-200 border-b border-[#2b303a] px-3 flex items-center justify-between gap-3 select-none z-20">
      {/* 左侧：精密工作站 Logo + 当前文档 + 快捷新建/导出 */}
      <div className="flex items-center gap-2.5 min-w-0 shrink-0">
        <div className="flex items-center gap-2">
          <div className="w-6 h-6 rounded bg-[#2563eb] text-white flex items-center justify-center font-mono text-[11px] font-bold tracking-tighter shadow-inner">
            NC
          </div>
          <span className="text-[13px] font-semibold text-white tracking-tight hidden xl:inline">
            智铣工坊
          </span>
          <span className="text-[9.5px] text-slate-500 font-mono hidden xl:inline" title="前端构建版本（硬刷新后应变化）">v{appPkg.version}</span>
        </div>

        <div className="h-4 w-px bg-[#2f3540]" />

        <div className="flex items-center gap-1">
          <button
            type="button"
            onClick={onResetBlank}
            title="新建全新空白工程（从选择 XY / XZ / YZ 基准面开始画草图）"
            className="h-7 px-2 rounded hover:bg-[#262b34] text-[11px] text-slate-300 hover:text-white inline-flex items-center gap-1 transition-colors"
          >
            <FilePlus2 className="w-3.5 h-3.5 text-slate-400" />
            <span className="hidden md:inline">新建</span>
          </button>
          {onSaveProject && (
            <button
              type="button"
              onClick={onSaveProject}
              title={
                hasUnsavedChanges
                  ? '当前工程有未保存修改 · 点击保存或按 ⌘/Ctrl+S'
                  : '保存当前工程文件（.aicnc.json · 快捷键 ⌘/Ctrl+S）'
              }
              className="relative h-7 px-2 rounded hover:bg-[#262b34] text-[11px] text-slate-300 hover:text-white inline-flex items-center gap-1 transition-colors"
            >
              <Save className="w-3.5 h-3.5 text-sky-400" />
              <span className="hidden xl:inline">保存</span>
              {hasUnsavedChanges && (
                <span
                  className="w-1.5 h-1.5 rounded-full bg-amber-400 shrink-0"
                  title="有未保存的更改"
                />
              )}
            </button>
          )}
          {onLoadProject && (
            <>
              <button
                type="button"
                onClick={() => projectFileRef.current?.click()}
                title="打开已保存的工程文件（.aicnc.json）"
                className="h-7 px-2 rounded hover:bg-[#262b34] text-[11px] text-slate-300 hover:text-white inline-flex items-center gap-1 transition-colors"
              >
                <FolderOpen className="w-3.5 h-3.5 text-amber-400" />
                <span className="hidden xl:inline">打开</span>
              </button>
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
            </>
          )}
          <button
            type="button"
            onClick={onExportStep}
            title="使用 OpenCASCADE 导出标准 .STEP 3D 模型（可在 Fusion 360 / SolidWorks 中打开）"
            className="h-7 px-2 rounded hover:bg-[#262b34] text-[11px] text-slate-300 hover:text-white inline-flex items-center gap-1 transition-colors"
          >
            <Download className="w-3.5 h-3.5 text-emerald-400" />
            <span className="hidden md:inline">导出 STEP</span>
          </button>
          {(onUndo || onRedo) && (
            <div className="flex items-center gap-0.5 pl-1 border-l border-[#2f3540] ml-0.5">
              <button
                type="button"
                disabled={!canUndo}
                onClick={onUndo}
                title="撤销上一步 (⌘Z / Ctrl+Z)"
                className="h-7 w-7 rounded hover:bg-[#262b34] disabled:opacity-30 text-slate-300 hover:text-white flex items-center justify-center transition-colors"
              >
                <Undo2 className="w-3.5 h-3.5" />
              </button>
              <button
                type="button"
                disabled={!canRedo}
                onClick={onRedo}
                title="重做 (⇧⌘Z / Ctrl+Y)"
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
              <Icon className={`w-3.5 h-3.5 shrink-0 ${isActive ? 'text-[#3b82f6]' : 'text-slate-400'}`} />
              <span>{st.title}</span>
              {isActive && (
                <span className="absolute bottom-0 inset-x-0 h-[2px] bg-[#3b82f6]" />
              )}
            </button>
          );
        })}
      </nav>

      {/* 右侧：内核状态、刀库、AI 模型与帮助 */}
      <div className="flex items-center gap-1.5 shrink-0">
        {cadKernelName && (
          <span
            title={`当前几何内核：${cadKernelName}`}
            className="hidden xl:inline-flex items-center gap-1 px-2 h-7 rounded bg-[#21262e] border border-[#2f3642] text-[10px] font-mono text-emerald-400"
          >
            <span className="w-1.5 h-1.5 rounded-full bg-emerald-400" />
            OCP 8.0
          </span>
        )}

        <button
          id="tour-tool-btn"
          type="button"
          onClick={onOpenTools}
          title="管理实体刀库（铣刀、麻花钻、V型雕刻尖刀、球头浮雕刀）"
          className="h-7 px-2.5 rounded bg-[#232832] hover:bg-[#2c3340] border border-[#323947] text-[11px] font-medium text-slate-200 inline-flex items-center gap-1.5 transition-colors"
        >
          <Wrench className="w-3 h-3 text-slate-400" />
          <span>刀库</span>
          <span className="font-mono text-[10px] text-slate-400">
            {enabledToolCount != null && enabledToolCount < toolCount
              ? `${enabledToolCount}/${toolCount}`
              : toolCount}
          </span>
        </button>

        <button
          id="tour-ai-settings-btn"
          type="button"
          onClick={onOpenAI}
          title="配置 DeepSeek / OpenAI / 通义千问 / Ollama 统一多模态模型"
          className="h-7 px-2.5 rounded bg-[#232832] hover:bg-[#2c3340] border border-[#323947] text-[11px] font-medium text-slate-200 inline-flex items-center gap-1.5 transition-colors"
        >
          <Cpu className="w-3 h-3 text-blue-400" />
          <span className="hidden sm:inline">{aiConfig.model || 'AI 接口'}</span>
          <span
            className={`w-1.5 h-1.5 rounded-full ${
              aiConfigured ? 'bg-emerald-400' : 'bg-amber-400'
            }`}
          />
        </button>

        {onOpenAgent && (
          <button
            type="button"
            onClick={onOpenAgent}
            title="AI 多步工艺 Agent：计划→执行→CAM 安检复核→再修正；结果必须你手动应用"
            className="h-7 px-2.5 rounded bg-[#232832] hover:bg-[#2c3340] border border-[#323947] text-[11px] font-medium text-slate-200 inline-flex items-center gap-1.5 transition-colors"
          >
            <Bot className="w-3 h-3 text-emerald-400" />
            <span className="hidden lg:inline">AI Agent</span>
          </button>
        )}

        {onOpenGlobalAI && (
          <button
            type="button"
            onClick={onOpenGlobalAI}
            title="全局 AI 助手：在任何步骤用一句大白话改机床 / 材料 / 后处理 / 工艺参数"
            className="h-7 px-2.5 rounded bg-[#232832] hover:bg-[#2c3340] border border-[#323947] text-[11px] font-medium text-slate-200 inline-flex items-center gap-1.5 transition-colors"
          >
            <Sparkles className="w-3 h-3 text-violet-400" />
            <span className="hidden lg:inline">全局 AI</span>
          </button>
        )}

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
