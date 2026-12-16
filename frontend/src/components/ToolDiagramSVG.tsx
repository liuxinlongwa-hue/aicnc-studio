import React from 'react';
import type { ToolType } from '../types/cnc';

interface ToolDiagramSVGProps {
  type: ToolType;
  diameter: number;
  shankDiameter?: number;
  cornerRadius?: number;
  flutes: number;
  fluteLength: number;
  stickout: number;
  vAngleDeg?: number;
  leadAngleDeg?: number;
  tipDiameter?: number;
}

/**
 * 实时工程剖面标注图解（新手 5 秒看懂：刃径 D、柄径 Ds、刀尖圆角 R、有效刃长 Lc、夹头悬伸 L 与 45°/90° 主偏角）
 */
export const ToolDiagramSVG: React.FC<ToolDiagramSVGProps> = ({
  type,
  diameter,
  shankDiameter,
  cornerRadius = 0,
  flutes,
  fluteLength,
  stickout,
  vAngleDeg = 60,
  leadAngleDeg,
  tipDiameter = 0.2,
}) => {
  const d = Math.max(1, diameter || 6);
  const ds = Math.max(1, shankDiameter || (type === 'face_mill' ? Math.min(20, Math.max(12, d * 0.4)) : d));
  const L = Math.max(10, stickout || 26);
  const Lc = Math.max(3, Math.min(L - 2, fluteLength || 16));

  // 归一化绘图坐标系：viewBox 0 0 250 185，刀尖底部固定在 y = 152，夹头底面固定在 y = 34
  const cx = 128;
  const yHolderBot = 34;
  const yTip = 152;
  const totalPx = yTip - yHolderBot; // 118px 对应悬伸 L
  const lcPx = Math.max(22, Math.min(totalPx - 14, (Lc / L) * totalPx));
  const yFluteTop = yTip - lcPx;

  const maxDia = Math.max(d, ds, 8);
  const rCutPx = Math.max(8, Math.min(34, (d / maxDia) * 26));
  const rShankPx = Math.max(8, Math.min(30, (ds / maxDia) * 26));

  const angleLabel =
    type === 'v_bit' || type === 'chamfer_mill'
      ? `锥角 ${vAngleDeg}°`
      : type === 'drill' || type === 'center_drill'
        ? `钻尖 ${leadAngleDeg || 118}°`
        : type === 'face_mill'
          ? `主偏角 ${leadAngleDeg || 45}°`
          : type === 'ball_mill'
            ? `球头 R${(d / 2).toFixed(1)}`
            : `${flutes} 刃平底`;

  return (
    <div className="rounded-lg border border-[#cfd8e6] bg-[#f8fafc] p-2.5 flex flex-col justify-between">
      <div className="flex items-center justify-between text-[10.5px] mb-1">
        <span className="font-semibold text-slate-800">实时几何部位标注图</span>
        <span className="px-1.5 py-0.5 rounded bg-blue-50 border border-blue-200 text-blue-800 font-mono text-[10px]">
          {angleLabel}
        </span>
      </div>

      <svg viewBox="0 0 256 184" className="w-full h-[168px] select-none">
        <defs>
          <pattern id="holderHatch" width="6" height="6" patternUnits="userSpaceOnUse" patternTransform="rotate(45)">
            <line x1="0" y1="0" x2="0" y2="6" stroke="#475569" strokeWidth="1.5" />
          </pattern>
          <linearGradient id="shankGrad" x1="0" y1="0" x2="1" y2="0">
            <stop offset="0%" stopColor="#94a3b8" />
            <stop offset="40%" stopColor="#e2e8f0" />
            <stop offset="100%" stopColor="#64748b" />
          </linearGradient>
          <linearGradient id="fluteGrad" x1="0" y1="0" x2="1" y2="0">
            <stop offset="0%" stopColor="#4c1d95" />
            <stop offset="45%" stopColor="#7c3aed" />
            <stop offset="100%" stopColor="#2e1065" />
          </linearGradient>
        </defs>

        {/* 1. 顶部 ER 夹头螺母 / 刀柄防撞底面 */}
        <rect x={cx - 38} y={6} width={76} height={28} rx={3} fill="#1e293b" />
        <rect x={cx - 38} y={6} width={76} height={28} rx={3} fill="url(#holderHatch)" opacity={0.4} />
        <line x1={cx - 46} y1={yHolderBot} x2={cx + 46} y2={yHolderBot} stroke="#dc2626" strokeWidth="1.4" strokeDasharray="3 2" />
        <text x={cx} y={22} textAnchor="middle" fill="#e2e8f0" fontSize="9.5" fontWeight="600">
          夹头防撞底面
        </text>

        {/* 2. 刀柄（光杆部分，柄径 Ds） */}
        <rect
          x={cx - rShankPx}
          y={yHolderBot}
          width={rShankPx * 2}
          height={Math.max(8, yFluteTop - yHolderBot)}
          fill="url(#shankGrad)"
          stroke="#475569"
          strokeWidth="1"
        />

        {/* 3. 切削刃部分（按刀具类型实时绘制真实外形；面铣刀直观区分 45° 斜刃 vs 90° 方肩直刃） */}
        {type === 'face_mill' ? (() => {
          const is90 = (leadAngleDeg || 45) >= 75;
          return (
            <g>
              {is90 ? (
                <>
                  {/* 90° 方肩面铣刀盘：刀片侧刃垂直 90°，可贴直壁清根 */}
                  <rect
                    x={cx - rCutPx}
                    y={yFluteTop}
                    width={rCutPx * 2}
                    height={lcPx}
                    fill="#334155"
                    stroke="#0f172a"
                    strokeWidth="1.1"
                  />
                  <rect x={cx - rCutPx - 1} y={yTip - 14} width={9} height={14} rx={cornerRadius > 0 ? 2 : 0} fill="#f59e0b" stroke="#92400e" strokeWidth="0.9" />
                  <rect x={cx + rCutPx - 8} y={yTip - 14} width={9} height={14} rx={cornerRadius > 0 ? 2 : 0} fill="#f59e0b" stroke="#92400e" strokeWidth="0.9" />
                  <text x={cx} y={yTip - 4} textAnchor="middle" fill="#fde68a" fontSize="8" fontWeight="600">
                    90°直刃(可铣台阶)
                  </text>
                </>
              ) : (
                <>
                  {/* 45° 斜刃面铣刀盘：刀片呈 45° 斜着切入，省功率飞平面最轻快 */}
                  <path
                    d={`M ${cx - rCutPx} ${yFluteTop} L ${cx + rCutPx} ${yFluteTop} L ${cx + rCutPx} ${yTip - 11} L ${cx + rCutPx - 10} ${yTip} L ${cx - rCutPx + 10} ${yTip} L ${cx - rCutPx} ${yTip - 11} Z`}
                    fill="#334155"
                    stroke="#0f172a"
                    strokeWidth="1.1"
                  />
                  <polygon
                    points={`${cx - rCutPx - 1},${yTip - 13} ${cx - rCutPx + 8},${yTip - 13} ${cx - rCutPx + 12},${yTip} ${cx - rCutPx + 6},${yTip}`}
                    fill="#f59e0b"
                    stroke="#92400e"
                    strokeWidth="0.9"
                  />
                  <polygon
                    points={`${cx + rCutPx + 1},${yTip - 13} ${cx + rCutPx - 8},${yTip - 13} ${cx + rCutPx - 12},${yTip} ${cx + rCutPx - 6},${yTip}`}
                    fill="#f59e0b"
                    stroke="#92400e"
                    strokeWidth="0.9"
                  />
                  <text x={cx} y={yTip - 4} textAnchor="middle" fill="#fde68a" fontSize="8" fontWeight="600">
                    45°斜刃(省力飞面)
                  </text>
                </>
              )}
            </g>
          );
        })() : type === 'drill' || type === 'center_drill' ? (
          <g>
            <path
              d={`M ${cx - rCutPx} ${yFluteTop} L ${cx + rCutPx} ${yFluteTop} L ${cx + rCutPx} ${yTip - 12} L ${cx} ${yTip} L ${cx - rCutPx} ${yTip - 12} Z`}
              fill="url(#fluteGrad)"
              stroke="#312e81"
              strokeWidth="1"
            />
            {/* 麻花螺旋纹 */}
            {[0.25, 0.55, 0.82].map((t, i) => {
              const yy = yFluteTop + (lcPx - 12) * t;
              return (
                <line
                  key={i}
                  x1={cx - rCutPx + 1}
                  y1={yy + 7}
                  x2={cx + rCutPx - 1}
                  y2={yy - 5}
                  stroke="#ddd6fe"
                  strokeWidth="1.5"
                  opacity="0.8"
                />
              );
            })}
          </g>
        ) : type === 'v_bit' || type === 'chamfer_mill' ? (
          <g>
            <polygon
              points={`${cx - rCutPx},${yFluteTop} ${cx + rCutPx},${yFluteTop} ${cx + Math.max(1.5, tipDiameter * 2)},${yTip} ${cx - Math.max(1.5, tipDiameter * 2)},${yTip}`}
              fill="url(#fluteGrad)"
              stroke="#312e81"
              strokeWidth="1"
            />
            <line x1={cx} y1={yFluteTop + 4} x2={cx} y2={yTip - 2} stroke="#ddd6fe" strokeWidth="1.2" strokeDasharray="3 2" />
          </g>
        ) : type === 'ball_mill' ? (
          <g>
            <path
              d={`M ${cx - rCutPx} ${yFluteTop} L ${cx + rCutPx} ${yFluteTop} L ${cx + rCutPx} ${yTip - rCutPx} A ${rCutPx} ${rCutPx} 0 0 1 ${cx - rCutPx} ${yTip - rCutPx} Z`}
              fill="url(#fluteGrad)"
              stroke="#312e81"
              strokeWidth="1"
            />
            {[0.3, 0.65].map((t, i) => {
              const yy = yFluteTop + (lcPx - rCutPx) * t;
              return (
                <line
                  key={i}
                  x1={cx - rCutPx + 1}
                  y1={yy + 6}
                  x2={cx + rCutPx - 1}
                  y2={yy - 4}
                  stroke="#ddd6fe"
                  strokeWidth="1.5"
                  opacity="0.8"
                />
              );
            })}
          </g>
        ) : (
          <g>
            {/* 平底立铣刀 */}
            <rect
              x={cx - rCutPx}
              y={yFluteTop}
              width={rCutPx * 2}
              height={lcPx}
              fill="url(#fluteGrad)"
              stroke="#312e81"
              strokeWidth="1"
            />
            {[0.22, 0.5, 0.78].map((t, i) => {
              const yy = yFluteTop + lcPx * t;
              return (
                <line
                  key={i}
                  x1={cx - rCutPx + 1}
                  y1={yy + 6}
                  x2={cx + rCutPx - 1}
                  y2={yy - 5}
                  stroke="#ddd6fe"
                  strokeWidth="1.5"
                  opacity="0.8"
                />
              );
            })}
          </g>
        )}

        {/* 粗柄过渡锥提示（当柄径 > 刃径时） */}
        {rShankPx > rCutPx + 1 && (
          <polygon
            points={`${cx - rShankPx},${yFluteTop - 5} ${cx + rShankPx},${yFluteTop - 5} ${cx + rCutPx},${yFluteTop} ${cx - rCutPx},${yFluteTop}`}
            fill="#cbd5e1"
            stroke="#475569"
            strokeWidth="0.8"
          />
        )}

        {/* ===== 左侧标注 1：悬伸长 L（红/橙色，防撞夹头关键） ===== */}
        <line x1={22} y1={yHolderBot} x2={22} y2={yTip} stroke="#ea580c" strokeWidth="1.2" />
        <line x1={18} y1={yHolderBot} x2={cx - 42} y2={yHolderBot} stroke="#ea580c" strokeWidth="0.7" strokeDasharray="2 2" />
        <line x1={18} y1={yTip} x2={cx - rCutPx - 4} y2={yTip} stroke="#ea580c" strokeWidth="0.7" strokeDasharray="2 2" />
        <rect x={4} y={(yHolderBot + yTip) / 2 - 14} width={44} height={28} rx={3} fill="#fff7ed" stroke="#fdba74" strokeWidth="0.8" />
        <text x={26} y={(yHolderBot + yTip) / 2 - 2} textAnchor="middle" fill="#9a3412" fontSize="8.5" fontWeight="600">
          悬伸 L
        </text>
        <text x={26} y={(yHolderBot + yTip) / 2 + 10} textAnchor="middle" fill="#c2410c" fontSize="9" fontFamily="monospace" fontWeight="700">
          {L}mm
        </text>

        {/* ===== 右侧标注 2：有效刃长 Lc（紫色，最大有效切深） ===== */}
        <line x1={212} y1={yFluteTop} x2={212} y2={yTip} stroke="#7c3aed" strokeWidth="1.2" />
        <line x1={cx + rCutPx + 3} y1={yFluteTop} x2={216} y2={yFluteTop} stroke="#7c3aed" strokeWidth="0.7" strokeDasharray="2 2" />
        <line x1={cx + rCutPx + 3} y1={yTip} x2={216} y2={yTip} stroke="#7c3aed" strokeWidth="0.7" strokeDasharray="2 2" />
        <rect x={198} y={(yFluteTop + yTip) / 2 - 14} width={54} height={28} rx={3} fill="#f5f3ff" stroke="#c4b5fd" strokeWidth="0.8" />
        <text x={225} y={(yFluteTop + yTip) / 2 - 2} textAnchor="middle" fill="#5b21b6" fontSize="8.5" fontWeight="600">
          有效刃长 Lc
        </text>
        <text x={225} y={(yFluteTop + yTip) / 2 + 10} textAnchor="middle" fill="#6d28d9" fontSize="9" fontFamily="monospace" fontWeight="700">
          {Lc}mm
        </text>

        {/* ===== 右上标注 3：刀柄直径 Ds ===== */}
        <line x1={cx + rShankPx + 2} y1={yHolderBot + 10} x2={198} y2={yHolderBot + 10} stroke="#475569" strokeWidth="0.8" />
        <text x={200} y={yHolderBot + 13} fill="#334155" fontSize="9" fontFamily="monospace" fontWeight="600">
          柄径 Ø{ds}
        </text>

        {/* ===== 底部标注 4：切削刃径 D ===== */}
        <line x1={cx - rCutPx} y1={yTip + 14} x2={cx + rCutPx} y2={yTip + 14} stroke="#2563eb" strokeWidth="1.3" />
        <line x1={cx - rCutPx} y1={yTip + 4} x2={cx - rCutPx} y2={yTip + 18} stroke="#2563eb" strokeWidth="0.9" />
        <line x1={cx + rCutPx} y1={yTip + 4} x2={cx + rCutPx} y2={yTip + 18} stroke="#2563eb" strokeWidth="0.9" />
        <text x={cx} y={yTip + 28} textAnchor="middle" fill="#1d4ed8" fontSize="10" fontFamily="monospace" fontWeight="700">
          刃径 D=Ø{d}mm{cornerRadius > 0 ? ` · 刀尖R${cornerRadius}` : ''}
        </text>
      </svg>

      <div className="text-[10px] text-slate-500 leading-relaxed border-t border-slate-200 pt-1.5 mt-1">
        <strong className="text-slate-700">防撞提示：</strong>
        有效刃长 <strong className="text-violet-700">Lc</strong> 决定不剐蹭侧壁的最大切深；悬伸长{' '}
        <strong className="text-orange-700">L</strong> 决定夹头是否会撞到工件顶面或压板。
      </div>
    </div>
  );
};
