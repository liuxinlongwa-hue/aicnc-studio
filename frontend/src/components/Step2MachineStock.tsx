import React, { useEffect, useState } from 'react';
import { EyeOff, Factory, Gauge, Monitor, Pencil, Plus, Trash2 } from 'lucide-react';
import type {
  ControllerType,
  CoolantMode,
  FixtureZone,
  MachineOverride,
  MachineProfile,
  MaterialPreset,
  OriginMode,
  PartModel,
  SetupPlan,
  SpindleType,
  StockShape,
  ToolChangeMode,
} from '../types/cnc';
import { ClampingWizard } from './ClampingWizard';
import { RichTooltip } from './RichTooltip';

interface Step2MachineStockProps {
  part: PartModel;
  machines: MachineProfile[];
  customMachines?: MachineProfile[];
  materials: MaterialPreset[];
  machineId: string;
  machineOverride: MachineOverride;
  toolChangeMode: ToolChangeMode;
  onChangeMachine: (machine: MachineProfile) => void;
  onAddCustomMachine?: (machine: MachineProfile) => void;
  onDeleteCustomMachine?: (id: string) => void;
  onUpdateCustomMachine?: (machine: MachineProfile) => void;
  onChangeMachineOverride: (ov: MachineOverride) => void;
  onChangeToolChangeMode: (mode: ToolChangeMode) => void;
  onChangePart: (part: PartModel) => void;
  onDeleteStock?: () => void;
  onRestoreStock?: () => void;
}

const ORIGIN_OPTIONS: Array<{ mode: OriginMode; label: string; tag?: string }> = [
  { mode: 'top_front_left', label: '顶面左下角（矩形板料最推荐新手）' },
  { mode: 'top_center', label: '顶面正中心（对称件 / 圆棒分中）' },
  { mode: 'top_back_left', label: '顶面左上角（靠虎钳固定钳口）' },
  { mode: 'datum_hole_center', label: '主基准孔圆心分中（异型/铸锻毛坯专用）', tag: '异型推荐' },
];

const STOCK_SHAPES: Array<{ shape: StockShape; label: string; desc: string }> = [
  { shape: 'rectangular', label: '矩形板料', desc: '常规切割方料' },
  { shape: 'cylindrical', label: '圆形棒料', desc: '圆钢/法兰圆坯' },
  { shape: 'l_shaped', label: 'L型异型料', desc: '缺角/折弯异型' },
  { shape: 'irregular_cast', label: '铸锻异型坯', desc: '余量不均/找孔分中' },
];

export const Step2MachineStock: React.FC<Step2MachineStockProps> = ({
  part,
  machines,
  customMachines = [],
  materials,
  machineId,
  machineOverride,
  toolChangeMode,
  onChangeMachine,
  onAddCustomMachine,
  onDeleteCustomMachine,
  onUpdateCustomMachine,
  onChangeMachineOverride,
  onChangeToolChangeMode,
  onChangePart,
  onDeleteStock,
  onRestoreStock,
}) => {
  const allMachines = [...machines, ...customMachines];
  const currentMachine = allMachines.find((m) => m.id === machineId) ?? allMachines[0];
  const currentMaterial = materials.find((m) => m.id === part.material_id) ?? materials[0];

  const [showNewMachine, setShowNewMachine] = useState(false);
  const [editingMachineId, setEditingMachineId] = useState<string | null>(null);
  const [newMachName, setNewMachName] = useState('我的自定义 CNC');
  const [newMachCtrl, setNewMachCtrl] = useState<ControllerType>('fluidnc');
  const [newMachKw, setNewMachKw] = useState(0.75);
  const [newMachRpm, setNewMachRpm] = useState(4500);
  const [newMachX, setNewMachX] = useState(400);
  const [newMachY, setNewMachY] = useState(300);
  const [newMachZ, setNewMachZ] = useState(150);
  const [showAllMachines, setShowAllMachines] = useState(false);
  const [machineQuery, setMachineQuery] = useState('');
  const [hiddenMachineIds, setHiddenMachineIds] = useState<string[]>(() => {
    try { return JSON.parse(localStorage.getItem('aicnc_hidden_machines_v1') || '[]'); } catch { return []; }
  });

  useEffect(() => {
    try { localStorage.setItem('aicnc_hidden_machines_v1', JSON.stringify(hiddenMachineIds)); } catch { /* ignore */ }
  }, [hiddenMachineIds]);

  const _mq = machineQuery.trim().toLowerCase();
  const machineMatches = (m: MachineProfile) => !_mq || `${m.short_name} ${m.name}`.toLowerCase().includes(_mq);
  const visibleMachines = allMachines.filter((m) => m.id === machineId || (!hiddenMachineIds.includes(m.id) && machineMatches(m)));
  const otherVisibleCount = visibleMachines.filter((m) => m.id !== machineId).length;
  const expandMachineList = showAllMachines || !!_mq;
  const displayedMachines = expandMachineList ? visibleMachines : visibleMachines.filter((m) => m.id === machineId);

  const effPower = machineOverride.spindle_kw ?? currentMachine?.spindle_kw ?? 7.5;
  const effSpindleType: SpindleType =
    machineOverride.spindle_type ?? currentMachine?.spindle_type ?? 'industrial_bt';
  const effMaxRpm = machineOverride.max_rpm ?? currentMachine?.max_rpm ?? 8000;
  const effMinRpm = machineOverride.min_rpm ?? currentMachine?.min_rpm ?? 80;
  const effRigidity = machineOverride.rigidity_factor ?? currentMachine?.rigidity_factor ?? 0.9;
  const effTravelX = machineOverride.travel_x ?? currentMachine?.travel_x ?? 400;
  const effTravelY = machineOverride.travel_y ?? currentMachine?.travel_y ?? 300;
  const effTravelZ = machineOverride.travel_z ?? currentMachine?.travel_z ?? 150;
  const effMaxRapid = machineOverride.max_rapid_mm_min ?? currentMachine?.max_rapid_mm_min ?? 6000;
  const effCoolantMode: CoolantMode =
    machineOverride.coolant_mode ??
    currentMachine?.coolant_mode ??
    ((machineOverride.has_flood_coolant ?? currentMachine?.has_flood_coolant ?? true) ? 'flood' : 'dry_air');
  const stockShape: StockShape = part.stock_shape ?? 'rectangular';
  const [stockInputMode, setStockInputMode] = useState<'relative' | 'fixed'>('relative');
  const [showMachineConfig, setShowMachineConfig] = useState(false);

  const handleSaveNewMachine = () => {
    if (!onAddCustomMachine) return;
    const isDesktop = newMachCtrl === 'fluidnc' || newMachCtrl === 'grbl' || newMachCtrl === 'mach3' || newMachKw < 2.5;
    const isAtc = ['mitsubishi_atc', 'fanuc', 'haas', 'syntec', 'siemens_840d'].includes(newMachCtrl);
    const spindleType: SpindleType = !isDesktop
      ? 'industrial_bt'
      : newMachRpm >= 12000
        ? 'high_speed_router'
        : 'servo_spindle';
    const created: MachineProfile = {
      id: editingMachineId ?? `custom_mach_${Date.now()}`,
      name: newMachName.trim() || '我的自定义 CNC',
      short_name: newMachName.trim() || '我的自定义 CNC',
      category: isDesktop ? 'desktop' : 'industrial',
      controller: newMachCtrl,
      has_atc: isAtc,
      default_tool_change_mode: isAtc ? 'atc' : 'split_by_tool',
      travel_x: Math.max(50, newMachX),
      travel_y: Math.max(50, newMachY),
      travel_z: Math.max(30, newMachZ),
      min_rpm: spindleType === 'high_speed_router' ? 6000 : 150,
      max_rpm: Math.max(1000, newMachRpm),
      spindle_kw: Math.max(0.2, newMachKw),
      spindle_type: spindleType,
      rigidity_factor: !isDesktop ? 0.9 : spindleType === 'servo_spindle' ? 0.45 : 0.28,
      has_flood_coolant: !isDesktop,
      coolant_mode: isDesktop ? 'mql_mist' : 'flood',
      supports_canned_cycles: newMachCtrl !== 'fluidnc' && newMachCtrl !== 'grbl' && newMachCtrl !== 'siemens_840d',
      max_rapid_mm_min: isDesktop ? 6000 : 20000,
      description: '用户自定义保存的机床配置，可随时微调功率、行程、刚性与手感倍率。',
      novice_tip: isAtc
        ? '已配置自动刀库，上机前请确认各刀号 H 刀长补已录入。'
        : '无刀库手动换刀：建议开启「少换刀优先」并按刀分文件，每次换刀重对 Z0 最稳。',
    };
    if (editingMachineId && onUpdateCustomMachine) {
      onUpdateCustomMachine(created);
    } else {
      onAddCustomMachine(created);
    }
    setShowNewMachine(false);
    setEditingMachineId(null);
  };

  const startEditMachine = (m: MachineProfile) => {
    setEditingMachineId(m.id);
    setNewMachName(m.name);
    setNewMachCtrl(m.controller);
    setNewMachKw(m.spindle_kw);
    setNewMachRpm(m.max_rpm);
    setNewMachX(m.travel_x);
    setNewMachY(m.travel_y);
    setNewMachZ(m.travel_z);
    setShowNewMachine(true);
  };

  // 支持按 W（瓦特，如 750W 伺服）或 kW（千瓦，如 0.75kW）自由输入，不抢焦点、不强改数值
  const [powerUnit, setPowerUnit] = useState<'W' | 'kW'>(() => (effPower < 2.0 ? 'W' : 'kW'));
  const [powerDraft, setPowerDraft] = useState<string>(() =>
    effPower < 2.0 ? String(Math.round(effPower * 1000)) : String(effPower),
  );

  useEffect(() => {
    setPowerDraft(powerUnit === 'W' ? String(Math.round(effPower * 1000)) : String(Number(effPower.toFixed(3))));
  }, [effPower, powerUnit]);

  const applySpindleKw = (kw: number) => {
    const clamped = Math.max(0.1, Math.min(30, Number(kw.toFixed(3))));
    onChangeMachineOverride({ ...machineOverride, spindle_kw: clamped });
  };

  return (
    <div className="space-y-3">
      {/* 1. 置顶核心：当前机床与主轴 1 行紧凑摘要（配好一次长期不变，点击展开修改，把首屏留给毛坯、材料与对刀零点） */}
      <div className="rounded-md border border-[#d5dce6] bg-white overflow-hidden">
        <button
          type="button"
          onClick={() => setShowMachineConfig((v) => !v)}
          className="w-full px-3 py-2 flex items-center justify-between gap-2 hover:bg-slate-50 transition-colors text-left"
        >
          <div className="min-w-0">
            <div className="text-[11px] font-semibold text-slate-900 truncate">
              机床：{currentMachine?.short_name ?? '未选择'} · {effPower < 1 ? `${Math.round(effPower * 1000)}W` : `${effPower}kW`}
            </div>
            <div className="text-[11px] text-slate-500 truncate">
              最高 {effMaxRpm} RPM · {toolChangeMode === 'atc' ? '自动换刀 ATC' : toolChangeMode === 'split_by_tool' ? '按刀分文件' : '单文件 M00 暂停'}
            </div>
          </div>
          <span className="shrink-0 text-[11px] font-medium text-[#2563eb] px-2 py-0.5 rounded bg-blue-50 border border-blue-200">
            {showMachineConfig ? '收起' : '更换机床 / 主轴'}
          </span>
        </button>

        {showMachineConfig && (
          <div className="p-3 pt-2 border-t border-slate-100 space-y-3">
      {/* 机床选择（支持内置预设 + 自定义新增保存自己的机床） */}
      <div className="space-y-2">
        <div className="flex items-center justify-between">
          <div className="text-xs font-semibold text-slate-800">选择您的 CNC 机床</div>
          {onAddCustomMachine && (
            <button
              type="button"
              onClick={() => { setEditingMachineId(null); setShowNewMachine((v) => !v); }}
              className="inline-flex items-center gap-1 px-2 py-0.5 rounded border border-blue-200 bg-blue-50/70 hover:bg-blue-100 text-[11px] font-medium text-blue-800"
            >
              <Plus className="w-3 h-3" />
              <span>{showNewMachine ? '取消' : '新增我的机床'}</span>
            </button>
          )}
        </div>

        {showNewMachine && (
          <div className="rounded-md border border-blue-200 bg-blue-50/40 p-2.5 space-y-2 text-[11px]">
            <div className="grid grid-cols-2 gap-1.5">
              <label className="block">
                <span className="text-[11px] text-slate-600">机床名称</span>
                <input
                  type="text"
                  value={newMachName}
                  onChange={(e) => setNewMachName(e.target.value)}
                  className="mt-0.5 w-full h-7 px-2 rounded border border-slate-300 bg-white text-xs"
                  placeholder="如：我的 6040 伺服机"
                />
              </label>
              <label className="block">
                <span className="text-[11px] text-slate-600">控制系统</span>
                <select
                  value={newMachCtrl}
                  onChange={(e) => {
                    const c = e.target.value as ControllerType;
                    setNewMachCtrl(c);
                    if (c === 'fluidnc' || c === 'grbl' || c === 'mach3') {
                      setNewMachKw(0.75);
                      setNewMachRpm(4500);
                    } else {
                      setNewMachKw(7.5);
                      setNewMachRpm(8000);
                    }
                  }}
                  className="mt-0.5 w-full h-7 px-1.5 rounded border border-slate-300 bg-white text-xs"
                >
                  <option value="fluidnc">FluidNC（ESP32 桌面机）</option>
                  <option value="grbl">GRBL 1.1（Arduino 桌面机）</option>
                  <option value="mitsubishi_m60_m70">三菱 M60/M70（无刀库）</option>
                  <option value="mitsubishi_atc">三菱 M70/M80（带刀库 ATC）</option>
                  <option value="fanuc">FANUC 0i-MF（带刀库 ATC）</option>
                  <option value="haas">Haas VF-2（带刀库 ATC）</option>
                  <option value="syntec">新代 Syntec 6M（带刀库 ATC）</option>
                  <option value="linuxcnc">LinuxCNC（改造机）</option>
                  <option value="mach3">Mach3（桌面改造）</option>
                  <option value="siemens_840d">Siemens 840D（ISO 模式）</option>
                </select>
              </label>
            </div>
            <div className="grid grid-cols-5 gap-1">
              <label className="block">
                <span className="text-[11px] text-slate-600">功率kW</span>
                <input
                  type="number"
                  step="0.25"
                  value={newMachKw}
                  onChange={(e) => setNewMachKw(Number(e.target.value) || 0.75)}
                  className="mt-0.5 w-full h-7 px-1.5 rounded border border-slate-300 bg-white num-mono text-[11px]"
                />
              </label>
              <label className="block">
                <span className="text-[11px] text-slate-600">最高转</span>
                <input
                  type="number"
                  step="500"
                  value={newMachRpm}
                  onChange={(e) => setNewMachRpm(Number(e.target.value) || 4500)}
                  className="mt-0.5 w-full h-7 px-1.5 rounded border border-slate-300 bg-white num-mono text-[11px]"
                />
              </label>
              <label className="block">
                <span className="text-[11px] text-slate-600">行程X</span>
                <input
                  type="number"
                  value={newMachX}
                  onChange={(e) => setNewMachX(Number(e.target.value) || 300)}
                  className="mt-0.5 w-full h-7 px-1.5 rounded border border-slate-300 bg-white num-mono text-[11px]"
                />
              </label>
              <label className="block">
                <span className="text-[11px] text-slate-600">行程Y</span>
                <input
                  type="number"
                  value={newMachY}
                  onChange={(e) => setNewMachY(Number(e.target.value) || 200)}
                  className="mt-0.5 w-full h-7 px-1.5 rounded border border-slate-300 bg-white num-mono text-[11px]"
                />
              </label>
              <label className="block">
                <span className="text-[11px] text-slate-600">行程Z</span>
                <input
                  type="number"
                  value={newMachZ}
                  onChange={(e) => setNewMachZ(Number(e.target.value) || 120)}
                  className="mt-0.5 w-full h-7 px-1.5 rounded border border-slate-300 bg-white num-mono text-[11px]"
                />
              </label>
            </div>
            <button
              type="button"
              onClick={handleSaveNewMachine}
              className="w-full h-7 rounded bg-[#2563eb] hover:bg-[#1d4ed8] text-white text-[11px] font-medium"
            >
              {editingMachineId ? '更新并切换到这台机床' : '保存并切换到这台机床'}
            </button>
          </div>
        )}

        <div className="space-y-2">
          <div className="flex items-center gap-1.5">
            <input
              type="text"
              value={machineQuery}
              onChange={(e) => setMachineQuery(e.target.value)}
              placeholder="搜索机床（名称/型号）…"
              aria-label="搜索机床"
              className="flex-1 h-7 px-2 rounded border border-[#cfd7e3] bg-[#fafbfd] text-[11px]"
            />
            {expandMachineList && (
              <button
                type="button"
                onClick={() => { setShowAllMachines(false); setMachineQuery(''); }}
                className="h-7 px-2 rounded border border-slate-200 bg-white hover:bg-slate-50 text-[11px] text-slate-600 shrink-0"
              >
                收起列表
              </button>
            )}
          </div>
          {displayedMachines.map((m) => {
            const active = m.id === machineId;
            const isCustom = customMachines.some((cm) => cm.id === m.id);
            return (
              <div
                key={m.id}
                onClick={() => onChangeMachine(m)}
                role="button"
                tabIndex={0}
                onKeyDown={(e) => {
                  if (e.key === 'Enter' || e.key === ' ') onChangeMachine(m);
                }}
                className={`w-full p-2.5 rounded-xl border text-left transition-all cursor-pointer ${
                  active
                    ? 'bg-blue-50/70 border-blue-600 ring-1 ring-blue-600/20'
                    : 'bg-white border-slate-200 hover:border-slate-300'
                }`}
              >
                <div className="flex items-center justify-between gap-1.5">
                  <div className="flex items-center gap-2 min-w-0">
                    {m.category === 'industrial' ? (
                      <Factory className="w-4 h-4 text-slate-700 shrink-0" />
                    ) : (
                      <Monitor className="w-4 h-4 text-amber-600 shrink-0" />
                    )}
                    <span className="text-xs font-semibold text-slate-900 truncate">{m.short_name}</span>
                    {isCustom && (
                      <span className="px-1.5 py-0.2 rounded bg-blue-100 text-blue-700 text-[11px] font-medium shrink-0">
                        自定义
                      </span>
                    )}
                  </div>
                  <div className="flex items-center gap-1 shrink-0">
                    <span
                      className={`px-1.5 py-0.5 rounded text-[11px] font-medium ${
                        m.has_atc
                          ? 'bg-emerald-100 text-emerald-800'
                          : 'bg-amber-100 text-amber-800'
                      }`}
                    >
                      {m.has_atc ? '带自动刀库' : '无刀库 · 手动换刀'}
                    </span>
                    {!active && (
                      <button
                        type="button"
                        title="从列表里隐藏这台机床（可恢复）"
                        onClick={(e) => {
                          e.stopPropagation();
                          setHiddenMachineIds((prev) => (prev.includes(m.id) ? prev : [...prev, m.id]));
                        }}
                        className="p-1 rounded text-slate-400 hover:text-amber-600 hover:bg-amber-50"
                      >
                        <EyeOff className="w-3 h-3" />
                      </button>
                    )}
                    {isCustom && onUpdateCustomMachine && (
                      <button
                        type="button"
                        title="编辑自定义机床"
                        onClick={(e) => {
                          e.stopPropagation();
                          startEditMachine(m);
                        }}
                        className="p-1 rounded text-slate-400 hover:text-blue-600 hover:bg-blue-50"
                      >
                        <Pencil className="w-3 h-3" />
                      </button>
                    )}
                    {isCustom && onDeleteCustomMachine && (
                      <button
                        type="button"
                        title="删除自定义机床"
                        onClick={(e) => {
                          e.stopPropagation();
                          onDeleteCustomMachine(m.id);
                        }}
                        className="p-1 rounded text-slate-400 hover:text-red-600 hover:bg-red-50"
                      >
                        <Trash2 className="w-3 h-3" />
                      </button>
                    )}
                  </div>
                </div>
                <div className="mt-1 text-[11px] text-slate-500 font-mono">
                  行程 {m.travel_x}×{m.travel_y}×{m.travel_z} · 默认 {m.spindle_kw}kW · {m.max_rpm}RPM
                </div>
                {active && (
                  <div className="mt-1.5 rounded-md bg-white/90 border border-blue-200 px-2.5 py-1.5 text-[11px] text-slate-700">
                    {m.novice_tip}
                  </div>
                )}
              </div>
            );
          })}
          {!expandMachineList && otherVisibleCount > 0 && (
            <button
              type="button"
              onClick={() => setShowAllMachines(true)}
              className="w-full h-7 rounded border border-slate-200 bg-white hover:bg-slate-50 text-[11px] text-slate-600 font-medium"
            >
              展开其他机床（{otherVisibleCount} 台）
            </button>
          )}
          {hiddenMachineIds.length > 0 && (
            <button
              type="button"
              onClick={() => setHiddenMachineIds([])}
              className="w-full h-6 rounded text-[11px] text-slate-500 hover:text-slate-800 underline"
            >
              已隐藏 {hiddenMachineIds.length} 台机床 · 恢复显示
            </button>
          )}
        </div>
      </div>

      {/* 自定义主轴功率（支持 W / kW 自由输入，含 750W 伺服等快捷预设） */}
      <div className="rounded-md border border-[#d5dce6] bg-white p-3 space-y-2.5">
        <div className="flex items-center justify-between gap-2">
          <div className="flex items-center gap-1.5">
            <Gauge className="w-3.5 h-3.5 text-blue-700" />
            <span className="text-xs font-semibold text-slate-800">主轴功率与转速自定义</span>
            <RichTooltip glossaryKey="spindle_power" />
          </div>
          <div className="inline-flex rounded border border-[#d5dce6] bg-[#f7f8fa] p-0.5 text-[11px]">
            <button
              type="button"
              onClick={() => setPowerUnit('W')}
              className={`px-1.5 py-0.5 rounded-[3px] ${powerUnit === 'W' ? 'bg-[#181b20] text-white font-medium' : 'text-slate-600'}`}
            >
              瓦 (W)
            </button>
            <button
              type="button"
              onClick={() => setPowerUnit('kW')}
              className={`px-1.5 py-0.5 rounded-[3px] ${powerUnit === 'kW' ? 'bg-[#181b20] text-white font-medium' : 'text-slate-600'}`}
            >
              千瓦 (kW)
            </button>
          </div>
        </div>

        {/* 主轴驱动类型（伺服主轴恒扭矩 vs 高速电主轴 vs 工业 BT 主轴） */}
        <div className="grid grid-cols-3 gap-1">
          {(
            [
              { id: 'industrial_bt', label: '工业 BT 主轴', tip: '高刚性铸铁 + 强力水冷' },
              { id: 'servo_spindle', label: '小型伺服主轴', tip: '低速恒扭矩(如750W伺服)' },
              { id: 'high_speed_router', label: '高速电主轴', tip: '6000~24000RPM轻切' },
            ] as Array<{ id: SpindleType; label: string; tip: string }>
          ).map((st) => (
            <button
              key={st.id}
              type="button"
              title={st.tip}
              onClick={() =>
                onChangeMachineOverride({
                  ...machineOverride,
                  spindle_type: st.id,
                  min_rpm: st.id === 'high_speed_router' ? 6000 : st.id === 'servo_spindle' ? 150 : 80,
                  max_rpm: st.id === 'high_speed_router' ? 24000 : st.id === 'servo_spindle' ? 4500 : 8000,
                })
              }
              className={`py-1 px-1.5 rounded border text-[11px] font-medium transition-colors ${
                effSpindleType === st.id
                  ? 'bg-[#181b20] border-[#181b20] text-white'
                  : 'bg-[#f7f8fa] border-[#d5dce6] text-slate-700 hover:bg-slate-100'
              }`}
            >
              {st.label}
            </button>
          ))}
        </div>

        {/* 一键常见主轴功率快捷选择（含 750W 伺服） */}
        <div className="flex flex-wrap gap-1">
          {[
            { label: '750W 伺服', kw: 0.75, st: 'servo_spindle' as SpindleType },
            { label: '1.5kW', kw: 1.5 },
            { label: '2.2kW', kw: 2.2 },
            { label: '3.7kW', kw: 3.7 },
            { label: '5.5kW', kw: 5.5 },
            { label: '7.5kW', kw: 7.5 },
          ].map((preset) => {
            const active = Math.abs(effPower - preset.kw) < 0.02;
            return (
              <button
                key={preset.label}
                type="button"
                onClick={() => {
                  if (preset.kw < 1.0) setPowerUnit('W');
                  if (preset.st) {
                    onChangeMachineOverride({
                      ...machineOverride,
                      spindle_kw: preset.kw,
                      spindle_type: preset.st,
                      min_rpm: 150,
                      max_rpm: 4500,
                    });
                  } else {
                    applySpindleKw(preset.kw);
                  }
                }}
                className={`px-2 py-0.5 rounded border text-[11px] font-medium transition-colors ${
                  active
                    ? 'bg-[#2563eb] border-[#2563eb] text-white'
                    : 'bg-[#f7f8fa] border-[#d5dce6] text-slate-700 hover:bg-blue-50 hover:text-blue-800'
                }`}
              >
                {preset.label}
              </button>
            );
          })}
        </div>

        <div className="grid grid-cols-3 gap-2">
          <label className="block">
            <span className="text-[11px] text-slate-500">
              功率 ({powerUnit})
              <span className="ml-1 text-slate-400">
                {powerUnit === 'W' ? `=${effPower}kW` : `=${Math.round(effPower * 1000)}W`}
              </span>
            </span>
            <input
              type="text"
              inputMode="decimal"
              value={powerDraft}
              onChange={(e) => {
                const raw = e.target.value;
                setPowerDraft(raw);
                const parsed = parseFloat(raw);
                if (!Number.isNaN(parsed) && parsed > 0) {
                  const kw = powerUnit === 'W' ? parsed / 1000 : parsed;
                  if (kw >= 0.1 && kw <= 30) {
                    onChangeMachineOverride({ ...machineOverride, spindle_kw: Number(kw.toFixed(3)) });
                  }
                }
              }}
              onBlur={() => {
                const parsed = parseFloat(powerDraft);
                if (!Number.isNaN(parsed) && parsed > 0) {
                  applySpindleKw(powerUnit === 'W' ? parsed / 1000 : parsed);
                } else {
                  setPowerDraft(powerUnit === 'W' ? String(Math.round(effPower * 1000)) : String(effPower));
                }
              }}
              placeholder={powerUnit === 'W' ? '如 750' : '如 0.75'}
              className="mt-0.5 w-full h-8 px-2 rounded-md border border-slate-300 font-mono text-xs text-slate-900 focus:border-blue-600 focus:outline-none"
            />
          </label>
          <label className="block">
            <span className="text-[11px] text-slate-500">最低转速 RPM</span>
            <input
              type="number"
              step="50"
              min="50"
              value={effMinRpm}
              onChange={(e) => {
                const v = Number(e.target.value);
                if (v >= 10) onChangeMachineOverride({ ...machineOverride, min_rpm: v });
              }}
              className="mt-0.5 w-full h-8 px-2 rounded-md border border-slate-300 font-mono text-xs text-slate-900 focus:border-blue-600 focus:outline-none"
            />
          </label>
          <label className="block">
            <span className="text-[11px] text-slate-500">最高转速 RPM</span>
            <input
              type="number"
              step="500"
              min="500"
              value={effMaxRpm}
              onChange={(e) => {
                const v = Number(e.target.value);
                if (v >= 500) onChangeMachineOverride({ ...machineOverride, max_rpm: v });
              }}
              className="mt-0.5 w-full h-8 px-2 rounded-md border border-slate-300 font-mono text-xs text-slate-900 focus:border-blue-600 focus:outline-none"
            />
          </label>
        </div>
        {/* 4档机床结构刚性（直接决定安全吃刀深 ap、切宽 ae 与进给折减系数） */}
        <div className="pt-1 border-t border-slate-100 space-y-1">
          <div className="flex items-center justify-between">
            <span className="text-[11px] font-semibold text-slate-700">机身刚性等级</span>
            <span className="num-mono text-[11px] text-slate-500">刚性系数 {effRigidity.toFixed(2)}</span>
          </div>
          <div className="grid grid-cols-4 gap-1">
            {[
              { val: 1.1, label: '重型铸铁', tip: '大型加工中心/硬轨(系数1.10)' },
              { val: 0.9, label: '标准铸铁', tip: '常规三轴立加 M60/M70(系数0.90)' },
              { val: 0.48, label: '钢架小型', tip: '小型铸铁/钢架 750W伺服(系数0.48)' },
              { val: 0.26, label: '铝型材机', tip: '桌面铝型材雕刻机(系数0.26)' },
            ].map((rg) => {
              const active = Math.abs(effRigidity - rg.val) < 0.08;
              return (
                <button
                  key={rg.label}
                  type="button"
                  title={rg.tip}
                  onClick={() => onChangeMachineOverride({ ...machineOverride, rigidity_factor: rg.val })}
                  className={`py-1 px-1 rounded border text-[11px] font-medium transition-colors ${
                    active
                      ? 'bg-[#181b20] border-[#181b20] text-white'
                      : 'bg-[#f7f8fa] border-[#d5dce6] text-slate-700 hover:bg-slate-100'
                  }`}
                >
                  {rg.label}
                </button>
              );
            })}
          </div>
        </div>

        {/* 3种冷却/润滑方式（按材料自动修正 Vc/ap 并在高风险组合时主动预警） */}
        <div className="pt-1 border-t border-slate-100 space-y-1">
          <div className="text-[11px] font-semibold text-slate-700">冷却与润滑方式</div>
          <div className="grid grid-cols-3 gap-1">
            {(
              [
                { id: 'flood', label: '水冷切削液 (M08)', tip: '强力浇注水冷：切钢/304不锈钢首选，输出 M08' },
                { id: 'mql_mist', label: '微量雾冷 (M07)', tip: '油雾/酒精微量润滑：铝件防粘刀与小型机切钢首选，输出 M07' },
                { id: 'dry_air', label: '干切 / 吹气', tip: '仅吹气排屑：铸铁 HT250 / POM 塑料首选，304不锈钢干切会预警' },
              ] as Array<{ id: CoolantMode; label: string; tip: string }>
            ).map((cm) => {
              const active = effCoolantMode === cm.id;
              return (
                <button
                  key={cm.id}
                  type="button"
                  title={cm.tip}
                  onClick={() =>
                    onChangeMachineOverride({
                      ...machineOverride,
                      coolant_mode: cm.id,
                      has_flood_coolant: cm.id === 'flood',
                    })
                  }
                  className={`py-1 px-1 rounded border text-[11px] font-medium transition-colors ${
                    active
                      ? 'bg-[#2563eb] border-[#2563eb] text-white'
                      : 'bg-[#f7f8fa] border-[#d5dce6] text-slate-700 hover:bg-blue-50 hover:text-blue-800'
                  }`}
                >
                  {cm.label}
                </button>
              );
            })}
          </div>
        </div>

        {/* 三轴行程与快移速度自定义（不再写死） */}
        <div className="pt-1.5 border-t border-slate-100 space-y-1">
          <div className="text-[11px] font-semibold text-slate-700">三轴行程与快移速度 (mm)</div>
          <div className="grid grid-cols-4 gap-1.5">
            {(
              [
                { label: '行程 X', val: effTravelX, key: 'travel_x' as const },
                { label: '行程 Y', val: effTravelY, key: 'travel_y' as const },
                { label: '行程 Z', val: effTravelZ, key: 'travel_z' as const },
                { label: '快移上限', val: effMaxRapid, key: 'max_rapid_mm_min' as const },
              ] as const
            ).map((item) => (
              <label key={item.key} className="block">
                <span className="text-[11px] text-slate-500">{item.label}</span>
                <input
                  type="number"
                  step={item.key === 'max_rapid_mm_min' ? 500 : 10}
                  min={item.key === 'max_rapid_mm_min' ? 1000 : 30}
                  value={item.val}
                  onChange={(e) => {
                    const v = Number(e.target.value);
                    if (v > 0) onChangeMachineOverride({ ...machineOverride, [item.key]: v });
                  }}
                  className="mt-0.5 w-full h-7 px-1.5 rounded border border-slate-300 font-mono text-[11px] text-slate-900 focus:border-blue-600 focus:outline-none"
                />
              </label>
            ))}
          </div>
        </div>

        {/* 进给手感倍率已合并到 Step3「全局工艺参数」面板 */}
        <div className="pt-1.5 border-t border-slate-100">
          <p className="text-[11px] text-slate-500 leading-relaxed">
            进给 / 转速 / 切深 / 步距的整体倍率，已统一放到「③ 工艺与刀路」顶部的
            <span className="font-medium text-slate-700">全局工艺参数</span> 面板里设置（50%~200%）。
          </p>
        </div>
      </div>

      {/* 换刀方式 */}
      <div className="rounded-md border border-[#d5dce6] bg-white p-3 space-y-2">
        <div className="flex items-center gap-1">
          <span className="text-xs font-semibold text-slate-800">换刀方式设置</span>
          <RichTooltip glossaryKey="tool_change_mode" />
        </div>
        <div className="grid grid-cols-1 gap-1.5">
          <label
            className={`flex items-start gap-2 p-2 rounded-lg border cursor-pointer text-xs ${
              toolChangeMode === 'split_by_tool'
                ? 'border-blue-500 bg-blue-50/50'
                : 'border-slate-200 hover:bg-slate-50'
            }`}
          >
            <input
              type="radio"
              name="tc_mode"
              checked={toolChangeMode === 'split_by_tool'}
              onChange={() => onChangeToolChangeMode('split_by_tool')}
              className="mt-0.5"
            />
            <div>
              <div className="font-semibold text-slate-900">
                按刀拆分为多个 .nc 文件 <span className="text-emerald-700">（无刀库新手最安全）</span>
              </div>
              <div className="text-[11px] text-slate-500 mt-0.5">
                换完每把刀单独重对 Z0，杜绝 H 刀长补错位撞机。
              </div>
            </div>
          </label>

          <label
            className={`flex items-start gap-2 p-2 rounded-lg border cursor-pointer text-xs ${
              toolChangeMode === 'manual_m00'
                ? 'border-blue-500 bg-blue-50/50'
                : 'border-slate-200 hover:bg-slate-50'
            }`}
          >
            <input
              type="radio"
              name="tc_mode"
              checked={toolChangeMode === 'manual_m00'}
              onChange={() => onChangeToolChangeMode('manual_m00')}
              className="mt-0.5"
            />
            <div>
              <div className="font-semibold text-slate-900">单文件中间自动抬刀 M00 暂停换刀</div>
              <div className="text-[11px] text-slate-500 mt-0.5">
                适合已提前用对刀仪录好刀补表的熟练操作员。
              </div>
            </div>
          </label>

          {currentMachine?.has_atc && (
            <label
              className={`flex items-start gap-2 p-2 rounded-lg border cursor-pointer text-xs ${
                toolChangeMode === 'atc'
                  ? 'border-blue-500 bg-blue-50/50'
                  : 'border-slate-200 hover:bg-slate-50'
              }`}
            >
              <input
                type="radio"
                name="tc_mode"
                checked={toolChangeMode === 'atc'}
                onChange={() => onChangeToolChangeMode('atc')}
                className="mt-0.5"
              />
              <div>
                <div className="font-semibold text-slate-900">自动换刀 ATC（Txx M06 + G43 Hxx）</div>
              </div>
            </label>
          )}
        </div>
      </div>
          </div>
        )}
      </div>

      {/* 工件材料（高级灰蓝标题栏 + 下拉选择 + 切削线速度 Vc 通俗解释） */}
      <div className="rounded-lg border border-[#cfd8e6] bg-white shadow-xs overflow-hidden">
        <div className="px-3 py-2 bg-[#f1f5f9] border-b border-[#e2e8f0] flex items-center justify-between gap-2">
          <div className="flex items-center gap-2">
            <span className="w-1 h-3.5 rounded-full bg-[#2563eb]" />
            <span className="text-xs font-semibold text-slate-800 tracking-wide">工件材料</span>
          </div>
          {currentMaterial && (
            <span
              title="Vc 是切削线速度（单位 m/min，即刀刃每分钟切过金属的距离），硬料低、软料高，系统据此自动换算主轴转速 S"
              className="text-[11px] px-1.5 py-0.5 rounded bg-blue-50 border border-blue-200 text-blue-800 font-mono cursor-help"
            >
              线速 Vc {currentMaterial.vc_carbide_m_min} m/min
            </span>
          )}
        </div>
        <div className="p-3 space-y-2">
        <select
          value={part.material_id}
          onChange={(e) => onChangePart({ ...part, material_id: e.target.value })}
          aria-label="选择工件材料"
          className="w-full h-9 px-2.5 rounded-md border border-[#cfd7e3] bg-[#fafbfd] hover:bg-white focus:bg-white focus:border-[#2563eb] focus:outline-none text-xs font-medium text-slate-900"
        >
          {materials.map((mat) => (
            <option key={mat.id} value={mat.id}>
              {mat.name}（{mat.code} · 推荐线速 {mat.vc_carbide_m_min} m/min）
            </option>
          ))}
        </select>
        {currentMaterial && (
          <div className="rounded-md bg-slate-50 border border-slate-200 px-2.5 py-2 text-[11px] text-slate-600 leading-relaxed space-y-1">
            <div className="text-[11px] text-slate-500">
              <strong className="text-slate-700">什么是线速 Vc？</strong>
              刀刃每分钟切过金属的距离（m/min）。系统按材料线速与刀径自动换算最安全的主轴转速 S，无需手工查表。
            </div>
            <div>
              <span className="font-semibold text-slate-800">切削要点：</span>
              {currentMaterial.novice_tip}
            </div>
            {(currentMaterial.recommended_tool || currentMaterial.vc_range_text) && (
              <div className="rounded border border-slate-200 bg-white px-2 py-1.5 leading-relaxed">
                {currentMaterial.recommended_tool && (
                  <div>
                    <span className="font-semibold text-slate-800">标准推荐刀具：</span>
                    {currentMaterial.recommended_tool}
                    {currentMaterial.recommended_flutes ? ` · ${currentMaterial.recommended_flutes}` : ''}
                  </div>
                )}
                {currentMaterial.vc_range_text && (
                  <div className="text-[11px] text-slate-500">
                    公开切削数据参考：{currentMaterial.vc_range_text}；每齿进给 {currentMaterial.fz_range_text}
                  </div>
                )}
              </div>
            )}
            <div className="text-[11px] text-blue-800">
              <span className="font-semibold">冷却建议：</span>
              {currentMaterial.coolant_advice}
            </div>
          </div>
        )}
        </div>
      </div>

      {/* 毛坯余量与对刀零点（对标 Fusion 360：高级分栏头 + 三模式毛坯） */}
      <div className="rounded-lg border border-[#cfd8e6] bg-white shadow-xs overflow-hidden">
        <div className="px-3 py-2 bg-[#f1f5f9] border-b border-[#e2e8f0] flex items-center justify-between gap-2">
          <div className="flex items-center gap-1.5">
            <span className="w-1 h-3.5 rounded-full bg-emerald-600" />
            <span className="text-xs font-semibold text-slate-800 tracking-wide">毛坯与偏移余量</span>
            <RichTooltip glossaryKey="stock_allowance" />
          </div>
          <div className="inline-flex rounded border border-[#cfd8e6] bg-white p-0.5 text-[11px]">
            {(
              [
                { id: 'none', label: '精料无毛坯' },
                { id: 'relative', label: '相对偏移' },
                { id: 'fixed', label: '固定尺寸' },
              ] as const
            ).map((m) => {
              const active =
                (m.id === 'none' && part.has_stock === false) ||
                (m.id !== 'none' && part.has_stock !== false && stockInputMode === m.id);
              return (
                <button
                  key={m.id}
                  type="button"
                  onClick={() => {
                    if (m.id === 'none') {
                      onChangePart({
                        ...part,
                        has_stock: false,
                        stock_x: part.length_x,
                        stock_y: part.width_y,
                        stock_z: part.thickness_z,
                        stock_top_allowance: 0,
                        features: part.features.filter((f) => f.type !== 'top_face'),
                      });
                    } else {
                      setStockInputMode(m.id);
                      if (part.has_stock === false) {
                        const sx = Number((part.length_x + 4).toFixed(2));
                        const sy = Number((part.width_y + 4).toFixed(2));
                        const sz = Number((part.thickness_z + 1.5).toFixed(2));
                        const hasTop = part.features.some((f) => f.type === 'top_face');
                        onChangePart({
                          ...part,
                          has_stock: true,
                          stock_x: sx,
                          stock_y: sy,
                          stock_z: sz,
                          stock_top_allowance: 1.0,
                          features: hasTop
                            ? part.features.map((f) =>
                                f.type === 'top_face' ? { ...f, depth: 1.0, enabled: true } : f,
                              )
                            : [
                                {
                                  id: 'f_top',
                                  name: '顶面飞面找平',
                                  type: 'top_face',
                                  x: Number((part.length_x / 2).toFixed(2)),
                                  y: Number((part.width_y / 2).toFixed(2)),
                                  length: part.length_x,
                                  width: part.width_y,
                                  depth: 1.0,
                                  through: false,
                                  corner_radius: 0,
                                  hole_strategy: 'auto',
                                  wall_finish_allowance: 0,
                                  floor_finish_allowance: 0,
                                  chamfer: 0,
                                  enabled: true,
                                  notes: '顶面毛坯飞面余量',
                                },
                                ...part.features,
                              ],
                        });
                      }
                    }
                  }}
                  className={`px-1.5 py-0.5 rounded-[3px] transition-colors ${
                    active ? 'bg-[#181b20] text-white font-medium' : 'text-slate-600 hover:text-slate-900'
                  }`}
                >
                  {m.label}
                </button>
              );
            })}
          </div>
        </div>

        <div className="p-3 space-y-2.5">
        {part.has_stock === false ? (
          <div className="rounded bg-slate-50 border border-slate-200 px-2.5 py-2 text-[11px] text-slate-600 leading-relaxed">
            当前为<strong>精料直加工模式</strong>（成品与毛坯同为{' '}
            <span className="font-mono font-semibold text-slate-800">
              {part.length_x}×{part.width_y}×{part.thickness_z} mm
            </span>
            ，无多余外毛坯、不自动飞面）。如毛坯比成品大，点击上方「相对偏移」或「固定尺寸」即可设置侧边与顶面余量。
          </div>
        ) : (
          <div className="space-y-2">
            <label className="block">
              <span className="text-[11px] text-slate-500">毛坯形态（常规板料保持矩形即可）</span>
              <select
                value={stockShape}
                onChange={(e) => {
                  const s = e.target.value as StockShape;
                  const next: PartModel = {
                    ...part,
                    stock_shape: s,
                    stock_diameter:
                      s === 'cylindrical'
                        ? Math.max(part.stock_x, part.stock_y, part.stock_diameter ?? part.length_x + 4)
                        : part.stock_diameter,
                  };
                  if (s === 'irregular_cast' || s === 'l_shaped') {
                    next.origin_mode = 'datum_hole_center';
                  }
                  onChangePart(next);
                }}
                className="mt-0.5 w-full h-8 px-2 rounded-md border border-[#cfd7e3] bg-[#fafbfd] text-xs text-slate-900"
              >
                {STOCK_SHAPES.map((s) => (
                  <option key={s.shape} value={s.shape}>
                    {s.label} — {s.desc}
                  </option>
                ))}
              </select>
            </label>

            {stockInputMode === 'relative' ? (() => {
              const sideOff = Math.max(
                0,
                Number((((part.stock_x - part.length_x) + (part.stock_y - part.width_y)) / 4).toFixed(2)),
              );
              const topZ = Math.max(0, Number(part.stock_top_allowance.toFixed(2)));

              const applyOffsets = (ns: number, nt: number) => {
                const sx = Number((part.length_x + ns * 2).toFixed(2));
                const sy = Number((part.width_y + ns * 2).toFixed(2));
                const sz = Number((part.thickness_z + nt).toFixed(2));
                const hasTop = part.features.some((f) => f.type === 'top_face');
                let nextFeatures = part.features;
                if (nt > 0.05) {
                  nextFeatures = hasTop
                    ? part.features.map((f) => (f.type === 'top_face' ? { ...f, depth: nt, enabled: true } : f))
                    : [
                        {
                          id: 'f_top',
                          name: '顶面飞面找平',
                          type: 'top_face',
                          x: Number((part.length_x / 2).toFixed(2)),
                          y: Number((part.width_y / 2).toFixed(2)),
                          length: part.length_x,
                          width: part.width_y,
                          depth: nt,
                          through: false,
                          corner_radius: 0,
                          hole_strategy: 'auto',
                          wall_finish_allowance: 0,
                          floor_finish_allowance: 0,
                          chamfer: 0,
                          enabled: true,
                          notes: '顶面毛坯飞面余量',
                        },
                        ...part.features,
                      ];
                } else if (hasTop) {
                  nextFeatures = part.features.map((f) =>
                    f.type === 'top_face' ? { ...f, depth: 0, enabled: false } : f,
                  );
                }
                onChangePart({
                  ...part,
                  has_stock: true,
                  stock_x: sx,
                  stock_y: sy,
                  stock_diameter: stockShape === 'cylindrical' ? Math.max(sx, sy) : part.stock_diameter,
                  stock_z: sz,
                  stock_top_allowance: nt,
                  features: nextFeatures,
                });
              };

              return (
                <div className="space-y-2">
                  <div className="grid grid-cols-2 gap-2">
                    <label className="block">
                      <span className="text-[11px] text-slate-600">侧面余量（四周单边 mm）</span>
                      <input
                        type="number"
                        min={0}
                        step={0.5}
                        value={sideOff}
                        onChange={(e) => applyOffsets(Math.max(0, Number(e.target.value) || 0), topZ)}
                        className="mt-0.5 w-full h-8 px-2 rounded-md border border-slate-300 font-mono text-xs text-slate-900"
                      />
                    </label>
                    <label className="block">
                      <span className="text-[11px] text-slate-600">顶面余量（+Z 飞面 mm）</span>
                      <input
                        type="number"
                        min={0}
                        step={0.5}
                        value={topZ}
                        onChange={(e) => applyOffsets(sideOff, Math.max(0, Number(e.target.value) || 0))}
                        className="mt-0.5 w-full h-8 px-2 rounded-md border border-slate-300 font-mono text-xs text-slate-900"
                      />
                    </label>
                  </div>
                  <div className="flex items-center justify-between gap-1 text-[11px] bg-slate-50 border border-slate-200 rounded px-2 py-1">
                    <span className="text-slate-600 font-mono">
                      毛坯：{part.stock_x}×{part.stock_y}×{part.stock_z} mm
                    </span>
                    <div className="flex items-center gap-1">
                      <button
                        type="button"
                        onClick={() => applyOffsets(2, 1)}
                        className="px-1.5 py-0.5 rounded bg-white border border-slate-200 hover:bg-blue-50 text-slate-600"
                      >
                        侧面+2 顶面+1
                      </button>
                      <button
                        type="button"
                        onClick={() => applyOffsets(0, 1)}
                        className="px-1.5 py-0.5 rounded bg-white border border-slate-200 hover:bg-blue-50 text-slate-600"
                      >
                        仅飞顶面
                      </button>
                    </div>
                  </div>
                </div>
              );
            })() : (
              <div className="grid grid-cols-4 gap-1.5">
                {stockShape === 'cylindrical' ? (
                  <label className="col-span-2 block">
                    <span className="text-[11px] text-slate-500">圆棒外径 Ø</span>
                    <input
                      type="number"
                      step="1"
                      value={part.stock_diameter ?? Math.max(part.stock_x, part.stock_y)}
                      onChange={(e) => {
                        const val = Math.max(part.length_x, Number(e.target.value) || part.length_x);
                        onChangePart({ ...part, stock_diameter: val, stock_x: val, stock_y: val });
                      }}
                      className="mt-0.5 w-full h-8 px-2 rounded-md border border-slate-300 font-mono text-xs text-slate-900"
                    />
                  </label>
                ) : (
                  <>
                    <label className="block">
                      <span className="text-[11px] text-slate-500">毛坯长 X</span>
                      <input
                        type="number"
                        step="0.5"
                        value={part.stock_x}
                        onChange={(e) =>
                          onChangePart({ ...part, stock_x: Math.max(part.length_x, Number(e.target.value) || part.length_x) })
                        }
                        className="mt-0.5 w-full h-8 px-1.5 rounded-md border border-slate-300 font-mono text-xs text-slate-900"
                      />
                    </label>
                    <label className="block">
                      <span className="text-[11px] text-slate-500">毛坯宽 Y</span>
                      <input
                        type="number"
                        step="0.5"
                        value={part.stock_y}
                        onChange={(e) =>
                          onChangePart({ ...part, stock_y: Math.max(part.width_y, Number(e.target.value) || part.width_y) })
                        }
                        className="mt-0.5 w-full h-8 px-1.5 rounded-md border border-slate-300 font-mono text-xs text-slate-900"
                      />
                    </label>
                  </>
                )}
                <label className="block">
                  <span className="text-[11px] text-slate-500">毛坯厚 Z</span>
                  <input
                    type="number"
                    step="0.5"
                    value={part.stock_z}
                    onChange={(e) =>
                      onChangePart({ ...part, stock_z: Math.max(part.thickness_z, Number(e.target.value) || part.thickness_z) })
                    }
                    className="mt-0.5 w-full h-8 px-1.5 rounded-md border border-slate-300 font-mono text-xs text-slate-900"
                  />
                </label>
                <label className="block">
                  <span className="text-[11px] text-slate-500">顶面 +Z</span>
                  <input
                    type="number"
                    step="0.5"
                    value={part.stock_top_allowance}
                    onChange={(e) => {
                      const val = Math.max(0, Number(e.target.value) || 0);
                      const next = { ...part, stock_top_allowance: val };
                      next.features = next.features.map((f) =>
                        f.type === 'top_face' ? { ...f, depth: val, enabled: val > 0.05 } : f,
                      );
                      onChangePart(next);
                    }}
                    className="mt-0.5 w-full h-8 px-1.5 rounded-md border border-slate-300 font-mono text-xs text-slate-900"
                  />
                </label>
              </div>
            )}
          </div>
        )}

        <div>
          <div className="flex items-center gap-1 mb-1">
            <span className="text-xs font-semibold text-slate-800">对刀零点（G54）</span>
            <RichTooltip glossaryKey="origin_g54" />
          </div>
          <select
            value={part.origin_mode}
            onChange={(e) => onChangePart({ ...part, origin_mode: e.target.value as OriginMode })}
            aria-label="选择对刀零点 G54"
            className="w-full h-8 px-2 rounded-md border border-[#cfd7e3] bg-[#fafbfd] hover:bg-white text-xs text-slate-900"
          >
            {ORIGIN_OPTIONS.map((opt) => (
              <option key={opt.mode} value={opt.mode}>
                {opt.label}
              </option>
            ))}
          </select>
        </div>

        <ClampingWizard part={part} onChangePart={onChangePart} />

        {/* 虎钳 / 压板禁区（实时显示在 3D 画布并参与硬碰撞安检） */}
        <div className="pt-2 border-t border-slate-100">
          <div className="flex items-center justify-between mb-1.5">
            <span className="text-xs font-semibold text-slate-800">
              装夹禁区防撞（虎钳 / 压板）
            </span>
            <span className="text-[11px] text-slate-500">
              当前 {(part.fixtures ?? []).length} 处禁区
            </span>
          </div>
          <div className="grid grid-cols-3 gap-1.5">
            <button
              type="button"
              onClick={() => onChangePart({ ...part, fixtures: [] })}
              className={`py-1.5 px-2 rounded-lg border text-[11px] font-medium ${
                (part.fixtures ?? []).length === 0
                  ? 'border-blue-600 bg-blue-50 text-blue-900'
                  : 'border-slate-200 text-slate-600 hover:bg-slate-50'
              }`}
            >
              无禁区
            </button>
            <button
              type="button"
              onClick={() => {
                const lz = part.thickness_z;
                const viseFixtures: FixtureZone[] = [
                  {
                    id: 'vise_front',
                    name: '前虎钳钢钳口',
                    kind: 'vise_jaw',
                    x_min: -10,
                    x_max: part.length_x + 10,
                    y_min: -22,
                    y_max: -3,
                    z_min: -lz - 12,
                    z_max: -(lz - 3.5),
                  },
                  {
                    id: 'vise_back',
                    name: '后固定虎钳口',
                    kind: 'vise_jaw',
                    x_min: -10,
                    x_max: part.length_x + 10,
                    y_min: part.width_y + 3,
                    y_max: part.width_y + 22,
                    z_min: -lz - 12,
                    z_max: -(lz - 3.5),
                  },
                ];
                onChangePart({ ...part, fixtures: viseFixtures });
              }}
              className={`py-1.5 px-2 rounded-lg border text-[11px] font-medium ${
                (part.fixtures ?? []).some((f) => f.kind === 'vise_jaw')
                  ? 'border-blue-600 bg-blue-50 text-blue-900'
                  : 'border-slate-200 text-slate-600 hover:bg-slate-50'
              }`}
              title="模拟前后虎钳夹持底面 3.5mm，若外轮廓铣太深或快移撞钳口将红标拦截"
            >
              虎钳前后夹持
            </button>
            <button
              type="button"
              onClick={() => {
                const clamps: FixtureZone[] = [
                  {
                    id: 'clamp_left',
                    name: '左侧压板螺栓',
                    kind: 'clamp',
                    x_min: -26,
                    x_max: -4,
                    y_min: part.width_y * 0.35,
                    y_max: part.width_y * 0.65,
                    z_min: -4,
                    z_max: 16,
                  },
                  {
                    id: 'clamp_right',
                    name: '右侧压板螺栓',
                    kind: 'clamp',
                    x_min: part.length_x + 4,
                    x_max: part.length_x + 26,
                    y_min: part.width_y * 0.35,
                    y_max: part.width_y * 0.65,
                    z_min: -4,
                    z_max: 16,
                  },
                ];
                onChangePart({ ...part, fixtures: clamps });
              }}
              className={`py-1.5 px-2 rounded-lg border text-[11px] font-medium ${
                (part.fixtures ?? []).some((f) => f.kind === 'clamp')
                  ? 'border-blue-600 bg-blue-50 text-blue-900'
                  : 'border-slate-200 text-slate-600 hover:bg-slate-50'
              }`}
              title="模拟左右压板高出工件顶面 16mm，系统自动抬高安全 Z 越过压板并做碰撞检测"
            >
              左右压板螺栓
            </button>
          </div>
        </div>

        {/* 多工序装夹工程（Setup Manager: OP1 / OP2 / OP3） */}
        <details className="rounded-lg border border-slate-200 bg-white px-2.5 py-2 text-[11px]">
          <summary className="cursor-pointer select-none font-semibold text-slate-800 flex items-center justify-between">
            <span>多工序装夹工程（OP1 / OP2 / OP3）</span>
            <span className="num-mono text-[10px] text-blue-600">
              {(part.setups ?? []).length > 0 ? `${part.setups!.length} 道装夹` : '默认单序 G54'}
            </span>
          </summary>
          <div className="mt-2 space-y-2">
            <div className="text-[10px] text-slate-500">
              为复杂多面件管理多道装夹（如 OP1 顶面 G54、OP2 翻面底面 G55、OP3 侧面 G56），可随零件项目保存并联动零点。
            </div>
            {(part.setups ?? []).map((st, idx) => (
              <div key={st.id} className="rounded border border-slate-200 bg-slate-50/70 p-2 space-y-1.5">
                <div className="flex items-center justify-between gap-2">
                  <input
                    type="text"
                    value={st.name}
                    onChange={(e) => {
                      const next = (part.setups ?? []).map((item) =>
                        item.id === st.id ? { ...item, name: e.target.value } : item,
                      );
                      onChangePart({ ...part, setups: next });
                    }}
                    className="h-6 px-1.5 rounded border border-slate-300 bg-white text-[11px] font-semibold flex-1 min-w-0"
                  />
                  <select
                    value={st.wcs}
                    onChange={(e) => {
                      const next = (part.setups ?? []).map((item) =>
                        item.id === st.id ? { ...item, wcs: e.target.value } : item,
                      );
                      onChangePart({ ...part, setups: next });
                    }}
                    className="h-6 px-1 rounded border border-slate-300 bg-white num-mono text-[11px]"
                  >
                    {['G54', 'G55', 'G56', 'G57', 'G58', 'G59'].map((w) => (
                      <option key={w} value={w}>{w}</option>
                    ))}
                  </select>
                  <select
                    value={st.orientation}
                    onChange={(e) => {
                      const next = (part.setups ?? []).map((item) =>
                        item.id === st.id ? { ...item, orientation: e.target.value as SetupPlan['orientation'] } : item,
                      );
                      onChangePart({ ...part, setups: next });
                    }}
                    className="h-6 px-1 rounded border border-slate-300 bg-white text-[11px]"
                  >
                    <option value="top">顶面 OP1</option>
                    <option value="bottom_flip">翻面 OP2</option>
                    <option value="side_a">立装侧面 A</option>
                    <option value="side_b">立装侧面 B</option>
                  </select>
                  <button
                    type="button"
                    onClick={() => {
                      const next = (part.setups ?? []).filter((item) => item.id !== st.id);
                      onChangePart({ ...part, setups: next });
                    }}
                    className="p-1 text-slate-400 hover:text-red-600"
                    title="删除此装夹"
                  >
                    <Trash2 className="w-3 h-3" />
                  </button>
                </div>
                <div className="flex items-center justify-between text-[10px] text-slate-500">
                  <span>第 {idx + 1} 序 · 原点 {st.origin_mode}</span>
                  <button
                    type="button"
                    onClick={() => onChangePart({ ...part, origin_mode: st.origin_mode })}
                    className="text-blue-600 hover:underline"
                  >
                    同步为主视口原点
                  </button>
                </div>
              </div>
            ))}
            <button
              type="button"
              onClick={() => {
                const cur = part.setups ?? [];
                const idx = cur.length + 1;
                const wcsList = ['G54', 'G55', 'G56', 'G57', 'G58', 'G59'];
                const newSetup: SetupPlan = {
                  id: `setup_${Date.now().toString().slice(-5)}_${idx}`,
                  name: idx === 1 ? 'OP1 顶面加工' : idx === 2 ? 'OP2 翻面底面' : `OP${idx} 装夹`,
                  wcs: wcsList[(idx - 1) % wcsList.length],
                  orientation: idx === 2 ? 'bottom_flip' : 'top',
                  origin_mode: part.origin_mode,
                  feature_ids: part.features.filter((f) => f.enabled).map((f) => f.id),
                  fixtures: part.fixtures ?? [],
                  enabled: true,
                };
                onChangePart({ ...part, setups: [...cur, newSetup] });
              }}
              className="w-full h-7 rounded border border-dashed border-blue-300 bg-blue-50/50 hover:bg-blue-50 text-blue-700 font-medium flex items-center justify-center gap-1"
            >
              <Plus className="w-3.5 h-3.5" />
              添加一道装夹工序（Setup）
            </button>
          </div>
        </details>
        </div>
      </div>
    </div>
  );
};
