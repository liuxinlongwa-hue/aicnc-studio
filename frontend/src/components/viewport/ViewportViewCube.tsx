import React from 'react';
import { Home } from 'lucide-react';
import type { PartModel, PlanResponse } from '../../types/cnc';

export type ViewDirection = 'iso' | 'top' | 'bottom' | 'front' | 'back' | 'left' | 'right';

interface ViewportViewCubeProps {
  part: PartModel;
  plan?: PlanResponse | null;
  cubeRef: React.RefObject<HTMLDivElement>;
  axisXRef: React.RefObject<SVGLineElement>;
  axisYRef: React.RefObject<SVGLineElement>;
  axisZRef: React.RefObject<SVGLineElement>;
  labelXRef: React.RefObject<SVGTextElement>;
  labelYRef: React.RefObject<SVGTextElement>;
  labelZRef: React.RefObject<SVGTextElement>;
  animateToView: (dir: ViewDirection) => void;
  hasThreadHole: boolean;
  showToolpaths: boolean;
  isSimMode: boolean;
  hasEngravePaths: boolean;
  useDexelStock: boolean;
}

const FACE_STYLE =
  'absolute inset-0 flex items-center justify-center text-[11px] font-semibold tracking-wider text-slate-700 bg-[#f8fafc]/95 border border-slate-400/70 hover:bg-[#2563eb] hover:text-white hover:border-[#1d4ed8] transition-colors cursor-pointer select-none shadow-inner';

/** 右上角 Fusion 360 风格 3D ViewCube + 实时联动 XYZ 三轴 + 尺寸标牌与图例。 */
export const ViewportViewCube: React.FC<ViewportViewCubeProps> = ({
  part,
  plan,
  cubeRef,
  axisXRef,
  axisYRef,
  axisZRef,
  labelXRef,
  labelYRef,
  labelZRef,
  animateToView,
  hasThreadHole,
  showToolpaths,
  isSimMode,
  hasEngravePaths,
  useDexelStock,
}) => (
  <div className="absolute top-2.5 right-2.5 z-10 flex flex-col items-end gap-1.5 select-none pointer-events-none">
    <div className="relative w-[102px] h-[102px] flex items-center justify-center pointer-events-auto">
      <button
        type="button"
        onClick={() => animateToView('iso')}
        title="回到默认立体等轴视角（Home / F）"
        className="absolute top-0 left-0 z-20 w-6 h-6 rounded bg-white/95 border border-slate-300 hover:bg-[#2563eb] hover:text-white hover:border-[#1d4ed8] text-slate-600 flex items-center justify-center shadow-sm transition-colors"
      >
        <Home className="w-3.5 h-3.5" />
      </button>

      <div style={{ perspective: '260px', width: 60, height: 60 }}>
        <div
          ref={cubeRef}
          style={{
            width: '100%',
            height: '100%',
            position: 'relative',
            transformStyle: 'preserve-3d',
            transform: 'translateZ(-30px)',
          }}
        >
          <button type="button" onClick={() => animateToView('front')} className={FACE_STYLE} style={{ transform: 'rotateY(0deg) translateZ(30px)' }}>前</button>
          <button type="button" onClick={() => animateToView('back')} className={FACE_STYLE} style={{ transform: 'rotateY(180deg) translateZ(30px)' }}>后</button>
          <button type="button" onClick={() => animateToView('right')} className={FACE_STYLE} style={{ transform: 'rotateY(90deg) translateZ(30px)' }}>右</button>
          <button type="button" onClick={() => animateToView('left')} className={FACE_STYLE} style={{ transform: 'rotateY(-90deg) translateZ(30px)' }}>左</button>
          <button type="button" onClick={() => animateToView('top')} className={FACE_STYLE} style={{ transform: 'rotateX(90deg) translateZ(30px)' }}>顶</button>
          <button type="button" onClick={() => animateToView('bottom')} className={FACE_STYLE} style={{ transform: 'rotateX(-90deg) translateZ(30px)' }}>底</button>
        </div>
      </div>

      <svg
        viewBox="0 0 48 48"
        className="absolute -bottom-1 -left-1 w-11 h-11 pointer-events-none drop-shadow-sm"
        aria-label="XYZ 机床三轴方向"
      >
        <circle cx="24" cy="24" r="2.2" fill="#334155" />
        <line ref={axisXRef} x1="24" y1="24" x2="40" y2="24" stroke="#dc2626" strokeWidth="2" strokeLinecap="round" />
        <line ref={axisYRef} x1="24" y1="24" x2="24" y2="12" stroke="#16a34a" strokeWidth="2" strokeLinecap="round" />
        <line ref={axisZRef} x1="24" y1="24" x2="24" y2="8" stroke="#2563eb" strokeWidth="2" strokeLinecap="round" />
        <text ref={labelXRef} x="44" y="27" fontSize="9.5" fontWeight="700" fill="#dc2626" textAnchor="middle">X</text>
        <text ref={labelYRef} x="24" y="8" fontSize="9.5" fontWeight="700" fill="#16a34a" textAnchor="middle">Y</text>
        <text ref={labelZRef} x="24" y="6" fontSize="9.5" fontWeight="700" fill="#2563eb" textAnchor="middle">Z</text>
      </svg>
    </div>

    <div className="bg-white/90 backdrop-blur border border-slate-300/80 rounded px-2 py-0.5 shadow-sm text-[11px] num-mono text-slate-700 whitespace-nowrap pointer-events-none">
      {part.has_body === false ? (
        <span className="font-sans text-slate-500">空坐标系（待草图拉伸）</span>
      ) : part.has_stock === false ? (
        <>成品 {part.length_x}×{part.width_y}×{part.thickness_z}（无毛坯余量）</>
      ) : (
        <>
          成品 {part.length_x}×{part.width_y}×{part.thickness_z}
          <span className="mx-1 text-slate-300">|</span>
          毛坯 {part.stock_x}×{part.stock_y}×{part.stock_z}
        </>
      )}
    </div>
    {hasThreadHole && (
      <div className="bg-white/90 backdrop-blur border border-slate-300/80 rounded px-2 py-0.5 shadow-sm text-[11px] text-slate-600 whitespace-nowrap pointer-events-none">
        <span className="text-teal-700 font-semibold">3/4 圈绿线</span> = 螺纹孔（国标画法）
      </div>
    )}
    {showToolpaths && (
      <div className="bg-white/95 backdrop-blur border border-slate-300/80 rounded px-2 py-0.5 shadow-sm flex items-center gap-2 text-[11px] text-slate-600 whitespace-nowrap pointer-events-none">
        {isSimMode ? (
          <>
            <span className="flex items-center gap-1"><i className="w-2.5 h-0.5 bg-emerald-500 inline-block" />已切</span>
            <span className="flex items-center gap-1"><i className="w-2.5 h-0.5 bg-slate-400 inline-block" />未切</span>
            <span className="flex items-center gap-1"><i className="w-2.5 h-0.5 bg-cyan-500 inline-block" />螺旋</span>
            {hasEngravePaths && (
              <span className="flex items-center gap-1"><i className="w-2.5 h-0.5 bg-violet-600 inline-block" />雕刻</span>
            )}
            <span className="flex items-center gap-1"><i className="w-2.5 h-0.5 bg-red-500 inline-block" />快移</span>
          </>
        ) : (
          <>
            <span className="flex items-center gap-1"><i className="w-2.5 h-0.5 bg-[#2563eb] inline-block" />切削</span>
            <span className="flex items-center gap-1"><i className="w-2.5 h-0.5 bg-cyan-500 inline-block" />螺旋</span>
            <span className="flex items-center gap-1"><i className="w-2.5 h-0.5 bg-[#f59e0b] inline-block" />下刀</span>
            {hasEngravePaths && (
              <span className="flex items-center gap-1"><i className="w-2.5 h-0.5 bg-violet-600 inline-block" />雕刻</span>
            )}
            <span className="flex items-center gap-1"><i className="w-2.5 h-0.5 bg-red-500 inline-block" />快移</span>
          </>
        )}
        {!!(plan?.warning_paths && plan.warning_paths.length > 0) && (
          <span className="flex items-center gap-1"><i className="w-2.5 h-0.5 bg-red-600 inline-block" />已跳过(红)</span>
        )}
      </div>
    )}
    {useDexelStock && (
      <div className="bg-white/95 backdrop-blur border border-slate-300/80 rounded px-2 py-0.5 shadow-sm flex items-center gap-2 text-[11px] text-slate-600 whitespace-nowrap pointer-events-none">
        <span className="flex items-center gap-1"><i className="w-2 h-2 rounded-[2px] bg-[#a3adb9] border border-slate-400 inline-block" />毛坯原色</span>
        <span className="flex items-center gap-1"><i className="w-2 h-2 rounded-[2px] bg-[#38b870] inline-block" />已切削(粗)</span>
        <span className="flex items-center gap-1"><i className="w-2 h-2 rounded-[2px] bg-[#5cdb8a] inline-block" />精修亮绿</span>
        <span className="flex items-center gap-1"><i className="w-2 h-2 rounded-[2px] bg-[#299e7a] inline-block" />孔壁</span>
      </div>
    )}
  </div>
);
