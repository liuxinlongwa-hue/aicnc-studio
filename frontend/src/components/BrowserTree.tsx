import React, { useEffect, useRef, useState } from 'react';
import {
  Box,
  ChevronDown,
  ChevronRight,
  CircleDot,
  Crosshair,
  Eye,
  EyeOff,
  Image as ImageIcon,
  Layers,
  PanelLeftOpen,
  PencilRuler,
  Pin,
  PinOff,
  Plus,
  ShieldAlert,
  Sparkles,
  Square,
  Trash2,
  Type,
} from 'lucide-react';
import type { FeatureItem, OriginMode, PartModel, SketchEntity } from '../types/cnc';
import { ContextMenu, type ContextMenuState } from './ContextMenu';

interface BrowserTreeProps {
  part: PartModel;
  selectedFeatureIds: string[];
  onToggleSelect: (id: string, multi: boolean) => void;
  onToggleEnable: (id: string) => void;
  onDeleteFeature: (id: string) => void;
  onDeleteStock: () => void;
  onDeleteBody: () => void;
  onRestoreStock: () => void;
  onChangeOrigin: (mode: OriginMode) => void;
  onDeleteSketchEntity: (id: string) => void;
  onOpenSketch: () => void;
  onStartBlankSketch: () => void;
  onJumpToStep: (step: number) => void;
  onMoveFeatureOrder?: (id: string, dir: -1 | 1) => void;
}

/**
 * Fusion 360 / SolidWorks 风格左侧工程浏览器树（Feature & CAM Browser）：
 * 支持全元素右键上下文菜单（毛坯删除/重建、原点切换、2D草图管理、特征抑制/删除/AI审查）。
 */
export const BrowserTree: React.FC<BrowserTreeProps> = React.memo(({
  part,
  selectedFeatureIds,
  onToggleSelect,
  onToggleEnable,
  onDeleteFeature,
  onDeleteStock,
  onDeleteBody,
  onRestoreStock,
  onChangeOrigin,
  onDeleteSketchEntity,
  onOpenSketch,
  onStartBlankSketch,
  onJumpToStep,
  onMoveFeatureOrder,
}) => {
  // 默认收缩在最左侧：鼠标移入自动滑出，移走自动收起（点图钉可临时固定）
  const [pinned, setPinned] = useState(false);
  const [hoverOpen, setHoverOpen] = useState(false);
  const leaveTimerRef = useRef<number | null>(null);
  const [openGroups, setOpenGroups] = useState({
    setup: true,
    sketches: true,
    machining: true,
    engraving: true,
    fixtures: true,
  });
  const [ctxMenu, setCtxMenu] = useState<ContextMenuState | null>(null);

  useEffect(() => {
    return () => {
      if (leaveTimerRef.current) window.clearTimeout(leaveTimerRef.current);
    };
  }, []);

  const handleMouseEnter = () => {
    if (leaveTimerRef.current) {
      window.clearTimeout(leaveTimerRef.current);
      leaveTimerRef.current = null;
    }
    setHoverOpen(true);
  };

  const handleMouseLeave = () => {
    if (pinned || ctxMenu) return;
    if (leaveTimerRef.current) window.clearTimeout(leaveTimerRef.current);
    leaveTimerRef.current = window.setTimeout(() => {
      setHoverOpen(false);
    }, 180);
  };

  const isExpanded = pinned || hoverOpen;

  const sketches = part.sketch_entities ?? [];
  const millingFeatures = part.features.filter(
    (f) => f.type !== 'engrave_text' && f.type !== 'engrave_image',
  );
  const engraveFeatures = part.features.filter(
    (f) => f.type === 'engrave_text' || f.type === 'engrave_image',
  );
  const fixtures = part.fixtures ?? [];
  const hasStock = part.has_stock !== false;

  if (!isExpanded) {
    return (
      <div
        onMouseEnter={handleMouseEnter}
        onMouseLeave={handleMouseLeave}
        className="w-9 shrink-0 bg-[#f6f7f9] border-r border-[#d7dce4] flex flex-col items-center py-2 gap-2 select-none cursor-pointer hover:bg-[#eef1f6] transition-colors"
        title="鼠标移入自动展开工程浏览器"
      >
        <button
          type="button"
          onClick={() => setHoverOpen(true)}
          title="展开工程浏览器"
          className="w-7 h-7 rounded hover:bg-slate-200/80 text-slate-600 flex items-center justify-center"
        >
          <PanelLeftOpen className="w-4 h-4" />
        </button>
        <div className="text-[11px] text-slate-500 [writing-mode:vertical-rl] tracking-widest mt-2">
          工程浏览器
        </div>
      </div>
    );
  }

  const featureIcon = (f: FeatureItem) => {
    if (f.type === 'hole') return <CircleDot className="w-3.5 h-3.5 text-blue-600 shrink-0" />;
    if (f.type === 'pocket' || f.type === 'slot') return <Square className="w-3.5 h-3.5 text-amber-600 shrink-0" />;
    if (f.type === 'engrave_text') return <Type className="w-3.5 h-3.5 text-violet-600 shrink-0" />;
    if (f.type === 'engrave_image') return <ImageIcon className="w-3.5 h-3.5 text-violet-600 shrink-0" />;
    return <Layers className="w-3.5 h-3.5 text-slate-500 shrink-0" />;
  };

  const renderFeatureRow = (f: FeatureItem) => {
    const active = selectedFeatureIds.includes(f.id);
    const holeBevelTag =
      f.type === 'hole'
        ? (f.chamfer ?? 0) > 0.15 && (f.bottom_chamfer ?? 0) > 0.15
          ? ` 正反C${f.chamfer}`
          : (f.top_fillet ?? 0) > 0.15 && (f.bottom_fillet ?? 0) > 0.15
            ? ` 正反R${f.top_fillet}`
            : (f.chamfer ?? 0) > 0.15
              ? ` C${f.chamfer}`
              : (f.top_fillet ?? 0) > 0.15
                ? ` R${f.top_fillet}`
                : ''
        : '';
    const meta =
      f.type === 'hole'
        ? `Ø${f.diameter}×${f.depth}${holeBevelTag}`
        : f.type === 'pocket' || f.type === 'slot'
          ? `R${f.corner_radius} D${f.depth}${(f.chamfer ?? 0) > 0.15 ? ` C${f.chamfer}` : (f.top_fillet ?? 0) > 0.15 ? ` R${f.top_fillet}` : ''}`
          : f.type === 'boss'
            ? `凸台 H${f.depth}${(f.chamfer ?? 0) > 0.15 ? ` C${f.chamfer}` : (f.top_fillet ?? 0) > 0.15 ? ` R${f.top_fillet}` : ''}`
            : f.type === 'chamfer_edge'
              ? `倒角 C${f.chamfer || f.depth}`
              : f.type === 'engrave_text'
                ? `深${f.depth}`
                : f.type === 'engrave_image'
                  ? `${f.engrave_mode === 'relief_raster' ? '浮雕' : '线稿'}`
                  : `${f.depth}mm`;

    return (
      <div
        key={f.id}
        onClick={(e) => onToggleSelect(f.id, e.shiftKey || e.metaKey || e.ctrlKey)}
        onContextMenu={(e) => {
          e.preventDefault();
          setCtxMenu({
            x: e.clientX,
            y: e.clientY,
            title: f.name,
            items: [
              {
                id: 'ai_rev',
                label: '选中并让 AI 审查 / 改尺寸',
                icon: <Sparkles className="w-3.5 h-3.5 text-blue-400" />,
                onClick: () => onToggleSelect(f.id, false),
              },
              {
                id: 'open_sk',
                label: '打开 2D 草图画板',
                icon: <PencilRuler className="w-3.5 h-3.5" />,
                onClick: onOpenSketch,
              },
              {
                id: 'tog',
                label: f.enabled ? '抑制（暂停加工此特征）' : '取消抑制（恢复加工）',
                icon: f.enabled ? <EyeOff className="w-3.5 h-3.5" /> : <Eye className="w-3.5 h-3.5" />,
                dividerBefore: true,
                onClick: () => onToggleEnable(f.id),
              },
              {
                id: 'del',
                label: '删除此特征',
                danger: true,
                icon: <Trash2 className="w-3.5 h-3.5" />,
                onClick: () => onDeleteFeature(f.id),
              },
            ],
          });
        }}
        className={`group flex items-center justify-between gap-1 px-2 py-1 rounded text-[11px] cursor-pointer transition-colors ${
          active
            ? 'bg-blue-600/10 text-blue-900 font-medium ring-1 ring-inset ring-blue-500/40'
            : f.enabled
              ? 'text-slate-700 hover:bg-slate-200/70'
              : 'text-slate-400 line-through hover:bg-slate-200/40'
        }`}
      >
        <div className="flex items-center gap-1.5 min-w-0">
          {featureIcon(f)}
          <span className="truncate">{f.name}</span>
          {(f.type === 'boss' || f.type === 'hole' || f.type === 'pocket' || f.type === 'slot') && (
            <span
              className="text-[11px] rounded px-1 bg-slate-200/70 text-slate-500 shrink-0"
              title={f.type === 'boss' ? '布尔：并集（+ 材料）' : '布尔：差集（− 材料）'}
            >
              {f.type === 'boss' ? '∪' : '−'}
            </span>
          )}
        </div>
        <div className="flex items-center gap-0.5 shrink-0">
          <span className="num-mono text-[11px] text-slate-400 group-hover:hidden">{meta}</span>
          <button
            type="button"
            onClick={(e) => {
              e.stopPropagation();
              onToggleEnable(f.id);
            }}
            title={f.enabled ? '暂停/抑制此特征加工' : '启用此特征加工'}
            className="inline-flex opacity-40 group-hover:opacity-100 transition-opacity p-0.5 rounded hover:bg-slate-300/70 text-slate-500"
          >
            {f.enabled ? <Eye className="w-3 h-3" /> : <EyeOff className="w-3 h-3" />}
          </button>
          {onMoveFeatureOrder && (
            <>
              <button
                type="button"
                onClick={(e) => {
                  e.stopPropagation();
                  onMoveFeatureOrder(f.id, -1);
                }}
                title="布尔顺序上移（特征树顺序）"
                className="inline-flex opacity-40 group-hover:opacity-100 transition-opacity p-0.5 rounded hover:bg-slate-300/70 text-slate-500 text-[11px] leading-none"
              >
                ↑
              </button>
              <button
                type="button"
                onClick={(e) => {
                  e.stopPropagation();
                  onMoveFeatureOrder(f.id, 1);
                }}
                title="布尔顺序下移（特征树顺序）"
                className="inline-flex opacity-40 group-hover:opacity-100 transition-opacity p-0.5 rounded hover:bg-slate-300/70 text-slate-500 text-[11px] leading-none"
              >
                ↓
              </button>
            </>
          )}
          <button
            type="button"
            onClick={(e) => {
              e.stopPropagation();
              onDeleteFeature(f.id);
            }}
            title="删除此特征"
            className="inline-flex opacity-40 group-hover:opacity-100 transition-opacity p-0.5 rounded hover:bg-red-100 text-slate-400 hover:text-red-600"
          >
            <Trash2 className="w-3 h-3" />
          </button>
        </div>
      </div>
    );
  };

  const renderSketchRow = (sk: SketchEntity) => {
    const label =
      sk.label ||
      (sk.kind === 'centerline'
        ? '中心线'
        : sk.kind === 'line'
          ? `直线 L=${Math.round(Math.hypot((sk.x2 ?? 0) - (sk.x1 ?? 0), (sk.y2 ?? 0) - (sk.y1 ?? 0)))}`
          : sk.kind === 'circle'
            ? `圆 Ø${sk.diameter ?? 10}`
            : sk.kind === 'rect'
              ? `矩形 ${sk.width ?? 20}×${sk.height ?? 16}`
              : sk.kind === 'slot'
                ? `直槽 ${sk.width ?? 30}×${sk.height ?? 10}`
                : `多边形 (${sk.points?.length ?? 0}点)`);
    return (
      <div
        key={sk.id}
        onClick={onOpenSketch}
        onContextMenu={(e) => {
          e.preventDefault();
          setCtxMenu({
            x: e.clientX,
            y: e.clientY,
            title: label,
            items: [
              {
                id: 'edit_sk',
                label: '在 2D 草图画板中编辑 / 拉伸',
                icon: <PencilRuler className="w-3.5 h-3.5 text-blue-400" />,
                onClick: onOpenSketch,
              },
              {
                id: 'del_sk',
                label: '删除此草图图元',
                danger: true,
                dividerBefore: true,
                icon: <Trash2 className="w-3.5 h-3.5" />,
                onClick: () => onDeleteSketchEntity(sk.id),
              },
            ],
          });
        }}
        className="group flex items-center justify-between gap-1 px-2 py-1 rounded text-[11px] cursor-pointer text-slate-700 hover:bg-slate-200/70"
      >
        <span className="flex items-center gap-1.5 min-w-0">
          <PencilRuler className={`w-3 h-3 shrink-0 ${sk.kind === 'centerline' ? 'text-amber-600' : 'text-blue-600'}`} />
          <span className="truncate">{label}</span>
        </span>
        <button
          type="button"
          onClick={(e) => {
            e.stopPropagation();
            onDeleteSketchEntity(sk.id);
          }}
          title="删除此草图图元"
          className="inline-flex opacity-40 group-hover:opacity-100 transition-opacity p-0.5 rounded hover:bg-red-100 text-slate-400 hover:text-red-600 shrink-0"
        >
          <Trash2 className="w-3 h-3" />
        </button>
      </div>
    );
  };

  const drawerContent = (
    <aside
      onMouseEnter={handleMouseEnter}
      onMouseLeave={handleMouseLeave}
      className={
        pinned
          ? 'w-[232px] shrink-0 bg-[#f6f7f9] border-r border-[#d7dce4] flex flex-col min-h-0 select-none'
          : 'absolute left-0 top-0 bottom-0 z-30 w-[238px] bg-[#f6f7f9]/98 backdrop-blur border-r border-[#cfd7e3] shadow-2xl flex flex-col min-h-0 select-none'
      }
    >
      {/* 标题栏 */}
      <div className="h-9 px-2.5 border-b border-[#e1e5ec] flex items-center justify-between bg-[#eef0f4]">
        <div className="flex items-center gap-1.5">
          <span className="text-[11px] font-semibold text-slate-700 tracking-wide uppercase">
            工程浏览器
          </span>
          {!pinned && (
            <span className="text-[11px] text-slate-400">移走自动收起</span>
          )}
        </div>
        <button
          type="button"
          onClick={() => {
            if (pinned) {
              setPinned(false);
              setHoverOpen(false);
            } else {
              setPinned(true);
            }
          }}
          title={pinned ? '取消固定（改为鼠标移走自动收起）' : '固定展开工程浏览器'}
          className={`p-1 rounded hover:bg-slate-200/80 ${pinned ? 'text-blue-600 bg-blue-50' : 'text-slate-500'}`}
        >
          {pinned ? <PinOff className="w-3.5 h-3.5" /> : <Pin className="w-3.5 h-3.5" />}
        </button>
      </div>

      {/* 树内容 */}
      <div className="flex-1 overflow-y-auto p-2 space-y-2 text-xs">
        {/* 1. 毛坯与坐标系 */}
        <div>
          <button
            type="button"
            onClick={() => setOpenGroups((g) => ({ ...g, setup: !g.setup }))}
            className="w-full flex items-center gap-1 py-1 px-1 text-[11px] font-semibold text-slate-600 hover:text-slate-900"
          >
            {openGroups.setup ? <ChevronDown className="w-3 h-3" /> : <ChevronRight className="w-3 h-3" />}
            <span>毛坯与坐标系</span>
          </button>
          {openGroups.setup && (
            <div className="pl-3 space-y-0.5 mt-0.5">
              {/* 实体本体节点（明确区分零件实体与外围毛坯，支持单独右键删除清空画布） */}
              {part.has_body !== false && (
                <div
                  onClick={() => onJumpToStep(1)}
                  onContextMenu={(e) => {
                    e.preventDefault();
                    setCtxMenu({
                      x: e.clientX,
                      y: e.clientY,
                      title: `零件实体 (${part.length_x}×${part.width_y}×${part.thickness_z})`,
                      items: [
                        {
                          id: 'open_sk_b',
                          label: '进入 2D 草图编辑',
                          icon: <PencilRuler className="w-3.5 h-3.5 text-blue-400" />,
                          onClick: onOpenSketch,
                        },
                        {
                          id: 'del_body',
                          label: '删除实体与毛坯（清空坐标系）',
                          danger: true,
                          dividerBefore: true,
                          icon: <Trash2 className="w-3.5 h-3.5" />,
                          onClick: onDeleteBody,
                        },
                      ],
                    });
                  }}
                  className="group w-full flex items-center justify-between px-2 py-1 rounded text-[11px] text-slate-700 hover:bg-slate-200/70 cursor-pointer"
                >
                  <span className="flex items-center gap-1.5 truncate">
                    <Layers className="w-3.5 h-3.5 text-blue-600 shrink-0" />
                    <span>零件实体</span>
                  </span>
                  <div className="flex items-center gap-0.5 shrink-0">
                    <span className="num-mono text-[11px] text-slate-500 group-hover:hidden">
                      {part.length_x}×{part.width_y}×{part.thickness_z}
                    </span>
                    <button
                      type="button"
                      onClick={(e) => {
                        e.stopPropagation();
                        onDeleteBody();
                      }}
                      title="删除实体与毛坯（清空坐标系）"
                      className="inline-flex opacity-40 group-hover:opacity-100 transition-opacity p-0.5 rounded hover:bg-red-100 text-slate-400 hover:text-red-600"
                    >
                      <Trash2 className="w-3 h-3" />
                    </button>
                  </div>
                </div>
              )}

              {hasStock ? (
                <div
                  onClick={() => onJumpToStep(2)}
                  onContextMenu={(e) => {
                    e.preventDefault();
                    setCtxMenu({
                      x: e.clientX,
                      y: e.clientY,
                      title: `毛坯 (${part.stock_x}×${part.stock_y}×${part.stock_z})`,
                      items: [
                        {
                          id: 'edit_st',
                          label: '编辑毛坯尺寸与余量',
                          icon: <Box className="w-3.5 h-3.5" />,
                          onClick: () => onJumpToStep(2),
                        },
                        {
                          id: 'del_st',
                          label: '删除毛坯（移除包络与飞面）',
                          danger: true,
                          dividerBefore: true,
                          icon: <Trash2 className="w-3.5 h-3.5" />,
                          onClick: onDeleteStock,
                        },
                      ],
                    });
                  }}
                  className="group w-full flex items-center justify-between px-2 py-1 rounded text-[11px] text-slate-700 hover:bg-slate-200/70 cursor-pointer"
                >
                  <span className="flex items-center gap-1.5 truncate">
                    <Box className="w-3.5 h-3.5 text-slate-500 shrink-0" />
                    <span>毛坯</span>
                  </span>
                  <div className="flex items-center gap-0.5 shrink-0">
                    <span className="num-mono text-[11px] text-slate-500 group-hover:hidden">
                      {part.stock_x}×{part.stock_y}×{part.stock_z}
                    </span>
                    <button
                      type="button"
                      onClick={(e) => {
                        e.stopPropagation();
                        onDeleteStock();
                      }}
                      title="删除毛坯（右键也可操作）"
                      className="inline-flex opacity-40 group-hover:opacity-100 transition-opacity p-0.5 rounded hover:bg-red-100 text-slate-400 hover:text-red-600"
                    >
                      <Trash2 className="w-3 h-3" />
                    </button>
                  </div>
                </div>
              ) : (
                <button
                  type="button"
                  onClick={onRestoreStock}
                  onContextMenu={(e) => {
                    e.preventDefault();
                    setCtxMenu({
                      x: e.clientX,
                      y: e.clientY,
                      title: '毛坯（已移除）',
                      items: [
                        {
                          id: 'add_st',
                          label: '重新创建毛坯包络',
                          icon: <Plus className="w-3.5 h-3.5 text-emerald-400" />,
                          onClick: onRestoreStock,
                        },
                      ],
                    });
                  }}
                  className="w-full flex items-center gap-1.5 px-2 py-1 rounded text-[11px] text-slate-400 hover:text-blue-700 hover:bg-slate-200/60"
                >
                  <Plus className="w-3 h-3" />
                  <span>无毛坯（点此创建毛坯）</span>
                </button>
              )}

              <button
                type="button"
                onClick={() => onJumpToStep(2)}
                onContextMenu={(e) => {
                  e.preventDefault();
                  setCtxMenu({
                    x: e.clientX,
                    y: e.clientY,
                    title: '快速切换 G54 对刀原点',
                    items: [
                      { id: 'o_c', label: '顶面正中心', onClick: () => onChangeOrigin('top_center') },
                      { id: 'o_fl', label: '顶面左下角', onClick: () => onChangeOrigin('top_front_left') },
                      { id: 'o_bl', label: '顶面左上角', onClick: () => onChangeOrigin('top_back_left') },
                      { id: 'o_dh', label: '主基准孔圆心分中', onClick: () => onChangeOrigin('datum_hole_center') },
                    ],
                  });
                }}
                className="w-full flex items-center justify-between px-2 py-1 rounded text-[11px] text-slate-700 hover:bg-slate-200/70"
              >
                <span className="flex items-center gap-1.5">
                  <Crosshair className="w-3.5 h-3.5 text-blue-600 shrink-0" />
                  <span>原点 G54</span>
                </span>
                <span className="text-[11px] text-slate-500">
                  {part.origin_mode === 'top_center'
                    ? '顶面中心'
                    : part.origin_mode === 'datum_hole_center'
                      ? '主孔圆心'
                      : '顶面角点'}
                </span>
              </button>
            </div>
          )}
        </div>

        {/* 1b. 2D 参数化草图分组（Fusion 360 风格：先草图再拉伸） */}
        <div>
          <button
            type="button"
            onClick={() => setOpenGroups((g) => ({ ...g, sketches: !g.sketches }))}
            className="w-full flex items-center justify-between py-1 px-1 text-[11px] font-semibold text-slate-600 hover:text-slate-900"
          >
            <span className="flex items-center gap-1">
              {openGroups.sketches ? <ChevronDown className="w-3 h-3" /> : <ChevronRight className="w-3 h-3" />}
              <span>2D 草图</span>
            </span>
            <span className="num-mono text-[11px] text-blue-600">{sketches.length}</span>
          </button>
          {openGroups.sketches && (
            <div className="pl-2 space-y-0.5 mt-0.5">
              {sketches.map(renderSketchRow)}
              <div className="flex items-center gap-1 px-1 pt-0.5">
                <button
                  type="button"
                  onClick={onOpenSketch}
                  className="flex-1 text-left px-1.5 py-0.5 rounded text-[11px] text-blue-700 hover:bg-blue-50"
                >
                  + 进入 2D 草图画板
                </button>
                <button
                  type="button"
                  onClick={onStartBlankSketch}
                  title="清空毛坯和实体，像 Fusion 360 一样从空白草图起步"
                  className="px-1.5 py-0.5 rounded text-[11px] text-slate-500 hover:text-slate-900 hover:bg-slate-200/70"
                >
                  空白草图
                </button>
              </div>
            </div>
          )}
        </div>

        {/* 2. 钻铣特征树 */}
        <div>
          <button
            type="button"
            onClick={() => setOpenGroups((g) => ({ ...g, machining: !g.machining }))}
            className="w-full flex items-center justify-between py-1 px-1 text-[11px] font-semibold text-slate-600 hover:text-slate-900"
          >
            <span className="flex items-center gap-1">
              {openGroups.machining ? <ChevronDown className="w-3 h-3" /> : <ChevronRight className="w-3 h-3" />}
              <span>钻铣特征</span>
            </span>
            <span className="num-mono text-[11px] text-slate-400">{millingFeatures.length}</span>
          </button>
          {openGroups.machining && (
            <div className="pl-2 space-y-0.5 mt-0.5">
              {millingFeatures.map(renderFeatureRow)}
            </div>
          )}
        </div>

        {/* 3. 雕刻图层 */}
        <div>
          <button
            type="button"
            onClick={() => setOpenGroups((g) => ({ ...g, engraving: !g.engraving }))}
            className="w-full flex items-center justify-between py-1 px-1 text-[11px] font-semibold text-slate-600 hover:text-slate-900"
          >
            <span className="flex items-center gap-1">
              {openGroups.engraving ? <ChevronDown className="w-3 h-3" /> : <ChevronRight className="w-3 h-3" />}
              <span>文字 / 图片雕刻</span>
            </span>
            <span className="num-mono text-[11px] text-violet-600">{engraveFeatures.length}</span>
          </button>
          {openGroups.engraving && (
            <div className="pl-2 space-y-0.5 mt-0.5">
              {engraveFeatures.length > 0 ? (
                engraveFeatures.map(renderFeatureRow)
              ) : (
                <div className="px-2 py-1 text-[11px] text-slate-400">
                  暂无雕刻图层（可在右侧添加文字或图片雕刻）
                </div>
              )}
            </div>
          )}
        </div>

        {/* 4. 装夹禁区 */}
        <div>
          <button
            type="button"
            onClick={() => setOpenGroups((g) => ({ ...g, fixtures: !g.fixtures }))}
            className="w-full flex items-center justify-between py-1 px-1 text-[11px] font-semibold text-slate-600 hover:text-slate-900"
          >
            <span className="flex items-center gap-1">
              {openGroups.fixtures ? <ChevronDown className="w-3 h-3" /> : <ChevronRight className="w-3 h-3" />}
              <span>装夹禁区</span>
            </span>
            <span className="num-mono text-[11px] text-slate-400">{fixtures.length}</span>
          </button>
          {openGroups.fixtures && (
            <div className="pl-3 space-y-0.5 mt-0.5">
              {fixtures.length > 0 ? (
                fixtures.map((fz) => (
                  <button
                    key={fz.id}
                    type="button"
                    onClick={() => onJumpToStep(2)}
                    className="w-full flex items-center gap-1.5 px-2 py-1 rounded text-[11px] text-red-800 hover:bg-red-50 truncate"
                  >
                    <ShieldAlert className="w-3 h-3 text-red-600 shrink-0" />
                    <span className="truncate">{fz.name}</span>
                  </button>
                ))
              ) : (
                <button
                  type="button"
                  onClick={() => onJumpToStep(2)}
                  className="w-full text-left px-2 py-1 text-[11px] text-slate-400 hover:text-blue-700"
                >
                  + 在步骤 2 添加虎钳/压板防撞
                </button>
              )}
            </div>
          )}
        </div>
      </div>

      {/* 底部选中提示 */}
      <div className="px-2.5 py-1.5 border-t border-[#e1e5ec] bg-[#eef0f4] text-[11px] text-slate-500">
        单击高亮 · 右键任意项弹出菜单
      </div>

      <ContextMenu menu={ctxMenu} onClose={() => setCtxMenu(null)} />
    </aside>
  );

  if (pinned) {
    return drawerContent;
  }

  return (
    <div className="relative w-9 shrink-0 h-full z-50">
      <div
        onMouseEnter={handleMouseEnter}
        onMouseLeave={handleMouseLeave}
        className="w-9 h-full bg-[#f6f7f9] border-r border-[#d7dce4]"
      />
      {drawerContent}
    </div>
  );
});
