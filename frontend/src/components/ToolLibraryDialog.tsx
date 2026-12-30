import React, { useEffect, useRef, useState } from 'react';
import { Pencil, Plus, Trash2, X } from 'lucide-react';
import type { SpindleDirection, ToolItem, ToolType } from '../types/cnc';
import { ToolDiagramSVG } from './ToolDiagramSVG';

interface ToolLibraryDialogProps {
  open: boolean;
  tools: ToolItem[];
  onClose: () => void;
  onChangeTools: (tools: ToolItem[]) => void;
  onResetDefaultTools?: () => void;
}

const TOOL_TYPE_LABELS: Record<ToolType, string> = {
  face_mill: '面铣刀盘',
  end_mill: '平底立铣刀',
  bull_nose: '圆鼻刀（牛鼻刀）',
  drill: '麻花钻',
  center_drill: '中心钻',
  chamfer_mill: '倒角刀',
  v_bit: 'V型雕刻尖刀',
  ball_mill: '球头浮雕刀',
  tap: '机用丝锥',
  thread_mill: '单牙/多牙螺纹铣刀',
  t_slot: 'T型槽铣刀',
};

export const ToolLibraryDialog: React.FC<ToolLibraryDialogProps> = ({
  open,
  tools,
  onClose,
  onChangeTools,
  onResetDefaultTools,
}) => {
  const dialogRef = useRef<HTMLDialogElement | null>(null);
  const [newTool, setNewTool] = useState<{
    name: string;
    type: ToolType;
    diameter: number;
    shank_diameter: number;
    corner_radius: number;
    flutes: number;
    flute_length: number;
    stickout: number;
    suitable_for_steel: boolean;
    spindle_direction: SpindleDirection;
    v_angle_deg: number;
    lead_angle_deg: number;
    tip_diameter: number;
  }>({
    name: 'Ø5 4刃钢用立铣刀',
    type: 'end_mill',
    diameter: 5,
    shank_diameter: 6,
    corner_radius: 0,
    flutes: 4,
    flute_length: 18,
    stickout: 26,
    suitable_for_steel: true,
    spindle_direction: 'M03',
    v_angle_deg: 60,
    lead_angle_deg: 45,
    tip_diameter: 0.2,
  });
  const [editingToolId, setEditingToolId] = useState<string | null>(null);

  useEffect(() => {
    const dlg = dialogRef.current;
    if (!dlg) return;
    if (open && !dlg.open) dlg.showModal();
    else if (!open && dlg.open) dlg.close();
  }, [open]);

  const handleStartEdit = (t: ToolItem) => {
    setEditingToolId(t.id);
    setNewTool({
      name: t.name,
      type: t.type,
      diameter: t.diameter,
      shank_diameter: t.shank_diameter ?? t.diameter,
      corner_radius: t.corner_radius ?? 0,
      flutes: t.flutes,
      flute_length: t.flute_length,
      stickout: t.stickout,
      suitable_for_steel: t.suitable_for_steel,
      spindle_direction: t.spindle_direction ?? 'M03',
      v_angle_deg: t.v_angle_deg ?? 60,
      lead_angle_deg: t.lead_angle_deg ?? 45,
      tip_diameter: t.tip_diameter ?? 0.2,
    });
  };

  const handleAdd = () => {
    if (editingToolId) {
      onChangeTools(
        tools.map((t) =>
          t.id === editingToolId
            ? {
                ...t,
                name: newTool.name || `Ø${newTool.diameter} 刀具`,
                type: newTool.type,
                diameter: newTool.diameter,
                shank_diameter: newTool.shank_diameter,
                corner_radius: newTool.type === 'face_mill' || newTool.type === 'end_mill' || newTool.type === 'bull_nose' ? newTool.corner_radius : 0,
                flutes: newTool.flutes,
                flute_length: newTool.flute_length,
                stickout: newTool.stickout,
                coating: newTool.suitable_for_steel ? (t.coating || 'AlTiN') : '无涂层',
                suitable_for_steel: newTool.suitable_for_steel,
                spindle_direction: newTool.spindle_direction,
                lead_angle_deg:
                  newTool.type === 'face_mill' || newTool.type === 'drill' || newTool.type === 'center_drill'
                    ? newTool.lead_angle_deg
                    : undefined,
                v_angle_deg: newTool.type === 'v_bit' || newTool.type === 'chamfer_mill' ? newTool.v_angle_deg : undefined,
                tip_diameter: newTool.type === 'v_bit' ? newTool.tip_diameter : undefined,
              }
            : t,
        ),
      );
      setEditingToolId(null);
      return;
    }
    const nextNum = Math.max(0, ...tools.map((t) => t.t_number)) + 1;
    const item: ToolItem = {
      id: `t_custom_${Date.now()}`,
      t_number: nextNum,
      name: newTool.name || `Ø${newTool.diameter} 刀具`,
      type: newTool.type,
      diameter: newTool.diameter,
      shank_diameter: newTool.shank_diameter,
      corner_radius: newTool.type === 'face_mill' || newTool.type === 'end_mill' || newTool.type === 'bull_nose' ? newTool.corner_radius : 0,
      flutes: newTool.flutes,
      flute_length: newTool.flute_length,
      stickout: newTool.stickout,
      material: '硬质合金',
      coating: newTool.suitable_for_steel ? 'AlTiN' : '无涂层',
      suitable_for_steel: newTool.suitable_for_steel,
      spindle_direction: newTool.spindle_direction,
      enabled: true,
      lead_angle_deg:
        newTool.type === 'face_mill' || newTool.type === 'drill' || newTool.type === 'center_drill'
          ? newTool.lead_angle_deg
          : undefined,
      v_angle_deg: newTool.type === 'v_bit' || newTool.type === 'chamfer_mill' ? newTool.v_angle_deg : undefined,
      tip_diameter: newTool.type === 'v_bit' ? newTool.tip_diameter : undefined,
      notes: '用户自定义录入刀具',
    };
    onChangeTools([...tools, item]);
  };

  const handleRemove = (id: string) => {
    if (tools.length <= 1) return;
    onChangeTools(tools.filter((t) => t.id !== id));
  };

  const handleToggleEnabled = (id: string) => {
    onChangeTools(
      tools.map((t) => (t.id === id ? { ...t, enabled: t.enabled === false ? true : false } : t)),
    );
  };

  const applyPresetSelection = (predicate: (t: ToolItem) => boolean) => {
    onChangeTools(tools.map((t) => ({ ...t, enabled: predicate(t) })));
  };

  const enabledCount = tools.filter((t) => t.enabled !== false).length;

  return (
    <dialog
      ref={dialogRef}
      aria-labelledby="tool-lib-title"
      onCancel={(e) => {
        e.preventDefault();
        onClose();
      }}
      className="w-[min(760px,95vw)]"
    >
      <div className="flex flex-col max-h-[86vh]">
        <div className="px-4 py-3 border-b border-[#2b303a] flex items-center justify-between bg-[#181b20] text-white">
          <div>
            <h1 id="tool-lib-title" className="text-sm font-semibold">
              实体刀库管理（铣削 · 钻孔 · V型雕刻 · 球头浮雕）
            </h1>
            <p className="text-[11px] text-slate-400 mt-0.5">
              系统严格只从此处真实刀具中自动排刀；缺刀、刃长不足或非钢用刀切钢会主动拦截。
            </p>
          </div>
          <button
            type="button"
            onClick={onClose}
            aria-label="关闭刀库"
            className="p-1.5 rounded text-slate-400 hover:text-white hover:bg-[#262b34]"
          >
            <X className="w-4 h-4" />
          </button>
        </div>

        <div className="p-4 overflow-y-auto space-y-3.5 text-xs bg-[#f7f8fa]">
          {/* 一键选择本次手头要用的刀具组合（勾选哪些刀，系统就只用哪些刀） */}
          <div className="flex flex-wrap items-center justify-between gap-2 rounded-md border border-[#d5dce6] bg-white px-3 py-2">
            <div className="flex flex-wrap items-center gap-1.5">
              <span className="text-[11px] font-semibold text-slate-700">
                本次启用 {enabledCount}/{tools.length} 把刀：
              </span>
              <button
                type="button"
                onClick={() => applyPresetSelection(() => true)}
                className="px-2 py-0.5 rounded border border-slate-200 bg-slate-50 hover:bg-slate-100 text-[11px] text-slate-700"
              >
                全选
              </button>
              <button
                type="button"
                onClick={() => {
                  const em6 = tools.find((t) => t.type === 'end_mill' && Math.abs(t.diameter - 6) < 0.2)
                    ?? tools.find((t) => t.type === 'end_mill');
                  applyPresetSelection((t) => Boolean(em6 && t.id === em6.id));
                }}
                className="px-2 py-0.5 rounded border border-blue-200 bg-blue-50/70 hover:bg-blue-100 text-[11px] text-blue-800 font-medium"
                title="只用一把 Ø6 立铣刀完成飞面、螺旋镗孔、型腔与外轮廓（0 换刀）"
              >
                一刀通吃（仅 Ø6）
              </button>
              <button
                type="button"
                onClick={() => {
                  const em6 = tools.find((t) => t.type === 'end_mill' && Math.abs(t.diameter - 6) < 0.2) ?? tools.find((t) => t.type === 'end_mill');
                  const ch = tools.find((t) => t.type === 'chamfer_mill');
                  const ball = tools.find((t) => t.type === 'ball_mill');
                  const ids = new Set([em6?.id, ch?.id, ball?.id].filter(Boolean));
                  applyPresetSelection((t) => ids.has(t.id));
                }}
                className="px-2 py-0.5 rounded border border-emerald-200 bg-emerald-50/70 hover:bg-emerald-100 text-[11px] text-emerald-800 font-medium"
                title="桌面机最推荐：Ø6立铣 + 90°倒角 + 球头圆角"
              >
                桌面极简（Ø6+倒角+球头）
              </button>
              <button
                type="button"
                onClick={() => {
                  const fm = tools.find((t) => t.type === 'face_mill');
                  const emBig = tools.find((t) => t.type === 'end_mill' && t.diameter >= 10);
                  const emMid = tools.find((t) => t.type === 'end_mill' && t.diameter >= 5 && t.diameter <= 6.5);
                  const ch = tools.find((t) => t.type === 'chamfer_mill');
                  const ball = tools.find((t) => t.type === 'ball_mill');
                  const ids = new Set([fm?.id, emBig?.id, emMid?.id, ch?.id, ball?.id].filter(Boolean));
                  applyPresetSelection((t) => ids.has(t.id));
                }}
                className="px-2 py-0.5 rounded border border-slate-200 bg-slate-50 hover:bg-slate-100 text-[11px] text-slate-700"
              >
                工业常用（飞面+Ø10+Ø6+倒角）
              </button>
            </div>
            {onResetDefaultTools && (
              <button
                type="button"
                onClick={onResetDefaultTools}
                className="text-[11px] text-slate-500 hover:text-slate-800 underline"
              >
                恢复默认刀库
              </button>
            )}
          </div>

          <div className="border border-[#d5dce6] rounded-md overflow-hidden bg-white">
            <table className="w-full text-left border-collapse">
              <thead className="bg-[#eef0f4] text-[11px] text-slate-600 border-b border-[#d5dce6]">
                <tr>
                  <th className="py-2 px-2.5 w-12">选用</th>
                  <th className="py-2 px-2.5">刀号</th>
                  <th className="py-2 px-2.5">刀具名称</th>
                  <th className="py-2 px-2.5">类型</th>
                  <th className="py-2 px-2.5">几何参数</th>
                  <th className="py-2 px-2.5">刃长/伸出</th>
                  <th className="py-2 px-2.5">钢件适用</th>
                  <th className="py-2 px-2.5 text-right">操作</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100">
                {tools.map((t) => {
                  const isOn = t.enabled !== false;
                  return (
                    <tr
                      key={t.id}
                      className={`hover:bg-slate-50 transition-opacity ${isOn ? '' : 'opacity-45 bg-slate-50/70'}`}
                    >
                      <td className="py-1.5 px-2.5">
                        <input
                          type="checkbox"
                          checked={isOn}
                          onChange={() => handleToggleEnabled(t.id)}
                          title={isOn ? '已启用：自动排刀可使用此刀' : '已停用：自动排刀不会选用此刀'}
                          className="w-3.5 h-3.5 accent-blue-600 cursor-pointer"
                        />
                      </td>
                      <td className="py-1.5 px-2.5 num-mono font-semibold text-slate-900">
                        T{String(t.t_number).padStart(2, '0')}
                      </td>
                      <td className={`py-1.5 px-2.5 font-medium ${isOn ? 'text-slate-800' : 'line-through text-slate-500'}`}>
                        {t.name}
                      </td>
                    <td className="py-1.5 px-2.5">
                      <span
                        className={`px-1.5 py-0.5 rounded text-[11px] font-medium ${
                          t.type === 'v_bit' || t.type === 'ball_mill'
                            ? 'bg-violet-50 text-violet-700 border border-violet-200'
                            : 'bg-slate-100 text-slate-600'
                        }`}
                      >
                        {TOOL_TYPE_LABELS[t.type] ?? t.type}
                      </span>
                    </td>
                    <td className="py-1.5 px-2.5 num-mono text-slate-700">
                      Ø{t.diameter} · {t.flutes}刃
                      {t.v_angle_deg ? ` · ${t.v_angle_deg}°` : ''}
                      {t.spindle_direction === 'M04' && (
                        <span className="ml-1 px-1 py-0.2 rounded bg-amber-100 text-amber-800 text-[11px]">M04左旋</span>
                      )}
                    </td>
                    <td className="py-1.5 px-2.5 num-mono text-slate-600">
                      {t.flute_length}/{t.stickout}mm
                    </td>
                    <td className="py-1.5 px-2.5">
                      <span
                        className={`px-1.5 py-0.5 rounded text-[11px] font-medium ${
                          t.suitable_for_steel
                            ? 'bg-emerald-50 text-emerald-700 border border-emerald-200'
                            : 'bg-slate-100 text-slate-500'
                        }`}
                      >
                        {t.suitable_for_steel ? 'A3钢可用' : '仅铝/塑料'}
                      </span>
                    </td>
                    <td className="py-1.5 px-2.5 text-right whitespace-nowrap">
                      <button
                        type="button"
                        onClick={() => handleStartEdit(t)}
                        className="p-1 rounded text-slate-400 hover:text-blue-600 hover:bg-blue-50 mr-0.5"
                        title="编辑此刀具参数"
                      >
                        <Pencil className="w-3.5 h-3.5" />
                      </button>
                      <button
                        type="button"
                        onClick={() => handleRemove(t.id)}
                        className="p-1 rounded text-slate-400 hover:text-red-600 hover:bg-red-50"
                        title="移除此刀具"
                      >
                        <Trash2 className="w-3.5 h-3.5" />
                      </button>
                    </td>
                  </tr>
                  );
                })}
              </tbody>
            </table>
          </div>

          {/* 快捷录入刀具（左表单 + 右实时工程剖面标注图，小白 5 秒看懂每个部位与防撞关系） */}
          <div className="rounded-lg border border-[#cfd8e6] bg-white overflow-hidden shadow-xs">
            <div className="px-3 py-2 bg-[#f1f5f9] border-b border-[#e2e8f0] flex items-center justify-between">
              <div className="flex items-center gap-2">
                <span className="w-1 h-3.5 rounded-full bg-[#2563eb]" />
                <span className="font-semibold text-slate-800 text-xs">
                  {editingToolId ? '正在编辑刀具参数（点击下方保存生效）' : '录入一把实体刀具（实时生成 3D 刀具与防撞校验）'}
                </span>
              </div>
              {editingToolId ? (
                <button
                  type="button"
                  onClick={() => setEditingToolId(null)}
                  className="text-[11px] text-blue-600 hover:underline"
                >
                  取消编辑，切回新增
                </button>
              ) : (
                <span className="text-[11px] text-slate-500">支持任意刃数 / 粗柄径 / 锥角与主偏角</span>
              )}
            </div>

            <div className="p-3 grid grid-cols-1 md:grid-cols-12 gap-3 items-stretch">
              <div className="md:col-span-7 space-y-2.5 flex flex-col justify-between">
                <div className="grid grid-cols-6 gap-2">
                  <label className="col-span-3">
                    <span className="text-[11px] text-slate-600 font-medium">刀具名称</span>
                    <input
                      type="text"
                      value={newTool.name}
                      onChange={(e) => setNewTool({ ...newTool, name: e.target.value })}
                      className="mt-0.5 w-full h-7 px-2 rounded border border-[#cfd7e3] bg-white text-xs"
                    />
                  </label>
                  <label className="col-span-3">
                    <span className="text-[11px] text-slate-600 font-medium">刀具类型</span>
                    <select
                      value={newTool.type}
                      onChange={(e) => {
                        const tp = e.target.value as ToolType;
                        const defD = tp === 'face_mill' ? 50 : tp === 'ball_mill' ? 4 : tp === 'v_bit' ? 6 : newTool.diameter;
                        const defShank = tp === 'face_mill' ? 20 : Math.max(4, defD);
                        setNewTool({
                          ...newTool,
                          type: tp,
                          name:
                            tp === 'v_bit'
                              ? '60° 尖刀 0.2mm V型雕刻刀'
                              : tp === 'ball_mill'
                                ? 'R2.0 Ø4 2刃球头刀'
                                : tp === 'chamfer_mill'
                                  ? 'Ø6 90° 3刃倒角刀'
                                  : tp === 'face_mill'
                                    ? 'Ø50 5刃 45° 面铣刀盘'
                                    : tp === 'drill'
                                      ? 'Ø6 118° 合金麻花钻'
                                      : 'Ø5 4刃钢用立铣刀',
                          diameter: defD,
                          shank_diameter: defShank,
                          corner_radius: tp === 'face_mill' ? 0.8 : tp === 'bull_nose' ? 1.0 : 0,
                          flutes: tp === 'face_mill' ? 5 : tp === 'drill' || tp === 'ball_mill' || tp === 'v_bit' ? 2 : tp === 'chamfer_mill' ? 3 : 4,
                          lead_angle_deg: tp === 'drill' ? 118 : 45,
                          v_angle_deg: tp === 'chamfer_mill' ? 90 : 60,
                        });
                      }}
                      className="mt-0.5 w-full h-7 px-1.5 rounded border border-[#cfd7e3] bg-white text-xs"
                    >
                      <option value="end_mill">平底立铣刀</option>
                      <option value="bull_nose">圆鼻刀（牛鼻刀）</option>
                      <option value="ball_mill">球头浮雕刀</option>
                      <option value="drill">麻花钻</option>
                      <option value="face_mill">面铣刀盘</option>
                      <option value="chamfer_mill">倒角刀</option>
                      <option value="v_bit">V型雕刻尖刀</option>
                      <option value="tap">机用丝锥</option>
                      <option value="thread_mill">螺纹铣刀</option>
                      <option value="t_slot">T型槽铣刀</option>
                    </select>
                  </label>
                </div>

                <div className="grid grid-cols-5 gap-2">
                  <label>
                    <span className="text-[11px] text-blue-700 font-medium">刃径 D(mm)</span>
                    <input
                      type="number"
                      step="0.5"
                      min="0.5"
                      value={newTool.diameter}
                      onChange={(e) => setNewTool({ ...newTool, diameter: Math.max(0.5, Number(e.target.value) || 4) })}
                      className="mt-0.5 w-full h-7 px-1.5 rounded border border-[#cfd7e3] bg-white num-mono text-xs"
                    />
                  </label>
                  <label>
                    <span className="text-[11px] text-slate-600 font-medium">柄径 Ds(mm)</span>
                    <input
                      type="number"
                      step="0.5"
                      min="1"
                      value={newTool.shank_diameter}
                      onChange={(e) => setNewTool({ ...newTool, shank_diameter: Math.max(1, Number(e.target.value) || 4) })}
                      className="mt-0.5 w-full h-7 px-1.5 rounded border border-[#cfd7e3] bg-white num-mono text-xs"
                    />
                  </label>
                  <label>
                    <span className="text-[11px] text-slate-600 font-medium">刃数</span>
                    <input
                      type="number"
                      min="1"
                      max="8"
                      value={newTool.flutes}
                      onChange={(e) => setNewTool({ ...newTool, flutes: Math.max(1, Math.min(8, Number(e.target.value) || 4)) })}
                      className="mt-0.5 w-full h-7 px-1.5 rounded border border-[#cfd7e3] bg-white num-mono text-xs"
                    />
                  </label>
                  <label>
                    <span className="text-[11px] text-violet-700 font-medium">有效刃长 Lc</span>
                    <input
                      type="number"
                      min="2"
                      value={newTool.flute_length}
                      onChange={(e) => setNewTool({ ...newTool, flute_length: Math.max(2, Number(e.target.value) || 15) })}
                      className="mt-0.5 w-full h-7 px-1.5 rounded border border-[#cfd7e3] bg-white num-mono text-xs"
                    />
                  </label>
                  <label>
                    <span className="text-[11px] text-orange-700 font-medium">悬伸长 L</span>
                    <input
                      type="number"
                      min="8"
                      value={newTool.stickout}
                      onChange={(e) => setNewTool({ ...newTool, stickout: Math.max(8, Number(e.target.value) || 25) })}
                      className="mt-0.5 w-full h-7 px-1.5 rounded border border-[#cfd7e3] bg-white num-mono text-xs"
                    />
                  </label>
                </div>

                {(newTool.type === 'v_bit' || newTool.type === 'chamfer_mill') && (
                  <div className="grid grid-cols-2 gap-2">
                    <label>
                      <span className="text-[11px] text-slate-600 font-medium">
                        {newTool.type === 'chamfer_mill' ? '倒角锥角 (°)' : 'V型夹角 (°)'}
                      </span>
                      <input
                        type="number"
                        value={newTool.v_angle_deg}
                        onChange={(e) => setNewTool({ ...newTool, v_angle_deg: Number(e.target.value) || 60 })}
                        className="mt-0.5 w-full h-7 px-2 rounded border border-[#cfd7e3] num-mono text-xs"
                      />
                    </label>
                    {newTool.type === 'v_bit' && (
                      <label>
                        <span className="text-[11px] text-slate-600 font-medium">刀尖平宽 (mm)</span>
                        <input
                          type="number"
                          step="0.1"
                          value={newTool.tip_diameter}
                          onChange={(e) => setNewTool({ ...newTool, tip_diameter: Number(e.target.value) || 0.2 })}
                          className="mt-0.5 w-full h-7 px-2 rounded border border-[#cfd7e3] num-mono text-xs"
                        />
                      </label>
                    )}
                  </div>
                )}

                {(newTool.type === 'face_mill' || newTool.type === 'drill' || newTool.type === 'end_mill' || newTool.type === 'bull_nose') && (
                  <div className="grid grid-cols-2 gap-2">
                    {(newTool.type === 'face_mill' || newTool.type === 'drill') && (
                      <label>
                        <span className="text-[11px] text-slate-600 font-medium">
                          {newTool.type === 'face_mill' ? '面铣主偏角 (°)' : '钻尖角 (°)'}
                        </span>
                        <select
                          value={newTool.lead_angle_deg}
                          onChange={(e) => setNewTool({ ...newTool, lead_angle_deg: Number(e.target.value) })}
                          className="mt-0.5 w-full h-7 px-2 rounded border border-[#cfd7e3] bg-white text-xs"
                        >
                          {newTool.type === 'face_mill' ? (
                            <>
                              <option value={45}>45° 斜刃（轻快省功率 · 仅飞平面）</option>
                              <option value={90}>90° 直刃（方肩刀盘 · 可铣台阶侧壁）</option>
                            </>
                          ) : (
                            <>
                              <option value={118}>118°（常规碳钢/铝标准钻尖）</option>
                              <option value={135}>135°（不锈钢/硬钢防打滑钻尖）</option>
                            </>
                          )}
                        </select>
                      </label>
                    )}
                    {(newTool.type === 'face_mill' || newTool.type === 'end_mill' || newTool.type === 'bull_nose') && (
                      <label>
                        <span className="text-[11px] text-amber-700 font-medium">
                          刀尖圆角 R (如 R0.4 / R0.8)
                        </span>
                        <input
                          type="number"
                          step="0.2"
                          min="0"
                          max="4"
                          value={newTool.corner_radius}
                          onChange={(e) =>
                            setNewTool({ ...newTool, corner_radius: Math.max(0, Number(e.target.value) || 0) })
                          }
                          className="mt-0.5 w-full h-7 px-2 rounded border border-[#cfd7e3] bg-white num-mono text-xs"
                        />
                      </label>
                    )}
                  </div>
                )}

                <div className="flex flex-wrap items-center justify-between gap-2 pt-1.5 border-t border-slate-100">
                  <div className="flex flex-wrap items-center gap-3">
                    <label className="inline-flex items-center gap-1.5 text-xs text-slate-700 cursor-pointer">
                      <input
                        type="checkbox"
                        checked={newTool.suitable_for_steel}
                        onChange={(e) => setNewTool({ ...newTool, suitable_for_steel: e.target.checked })}
                      />
                      <span>钢用涂层（AlTiN）</span>
                    </label>
                    <label className="inline-flex items-center gap-1 text-xs text-slate-700">
                      <span className="text-[11px] text-slate-500">转向:</span>
                      <select
                        value={newTool.spindle_direction}
                        onChange={(e) =>
                          setNewTool({ ...newTool, spindle_direction: e.target.value as SpindleDirection })
                        }
                        className="h-6 px-1.5 rounded border border-[#cfd7e3] bg-white text-[11px]"
                      >
                        <option value="M03">M03 正转</option>
                        <option value="M04">M04 反转</option>
                      </select>
                    </label>
                  </div>
                  <button
                    type="button"
                    onClick={handleAdd}
                    className="h-7 px-3 rounded bg-[#2563eb] hover:bg-[#1d4ed8] text-white text-xs font-medium inline-flex items-center gap-1 shadow-xs"
                  >
                    <Plus className="w-3.5 h-3.5" />
                    {editingToolId ? '保存修改' : '添加到刀库'}
                  </button>
                </div>
              </div>

              <div className="md:col-span-5">
                <ToolDiagramSVG
                  type={newTool.type}
                  diameter={newTool.diameter}
                  shankDiameter={newTool.shank_diameter}
                  cornerRadius={newTool.corner_radius}
                  flutes={newTool.flutes}
                  fluteLength={newTool.flute_length}
                  stickout={newTool.stickout}
                  vAngleDeg={newTool.v_angle_deg}
                  leadAngleDeg={newTool.lead_angle_deg}
                  tipDiameter={newTool.tip_diameter}
                />
              </div>
            </div>
          </div>
        </div>
      </div>
    </dialog>
  );
};
