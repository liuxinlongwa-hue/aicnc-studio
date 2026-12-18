import React, { useMemo } from 'react';
import { CheckCircle2, ShieldCheck, Wrench } from 'lucide-react';
import type { FixtureZone, PartModel } from '../types/cnc';

interface ClampingWizardProps {
  part: PartModel;
  onChangePart: (p: PartModel, note?: string) => void;
}

export const ClampingWizard: React.FC<ClampingWizardProps> = ({ part, onChangePart }) => {
  const th = part.thickness_z;
  const stockLen = part.stock_x;
  const stockW = part.stock_y;
  const clampH = Math.max(2, Math.min(5, Math.round(th * 0.25 * 10) / 10));
  const useVise = th >= 12;
  const hasThrough = useMemo(
    () =>
      part.features.some(
        (f) => f.enabled !== false && ((f.type === 'hole' && f.through) || (f.type === 'slot' && f.through)),
      ),
    [part.features],
  );
  const hasFixture = (part.fixtures ?? []).length > 0;

  const applyRecommended = () => {
    if (useVise) {
      const viseFixtures: FixtureZone[] = [
        {
          id: 'vise_front',
          name: '前虎钳钢钳口',
          kind: 'vise_jaw',
          x_min: -10,
          x_max: part.length_x + 10,
          y_min: -22,
          y_max: -3,
          z_min: -th - 12,
          z_max: -(th - clampH),
        },
        {
          id: 'vise_back',
          name: '后固定虎钳口',
          kind: 'vise_jaw',
          x_min: -10,
          x_max: part.length_x + 10,
          y_min: part.width_y + 3,
          y_max: part.width_y + 22,
          z_min: -th - 12,
          z_max: -(th - clampH),
        },
      ];
      onChangePart({ ...part, fixtures: viseFixtures }, `装夹向导：虎钳夹持底部 ${clampH}mm`);
    } else {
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
      onChangePart({ ...part, fixtures: clamps }, '装夹向导：左右压板压边');
    }
  };

  const steps = useVise
    ? [
        `虎钳夹持：夹住毛坯底部约 ${clampH} mm（不要夹到成品侧壁），钳口贴紧毛坯两侧。`,
        `露出高度约 ${(th - clampH).toFixed(1)} mm，足够加工顶面全部轮廓。`,
        `底面垫 2 块平键垫铁，高度 = ${clampH} mm，敲实后再锁紧。`,
        hasThrough ? '有通孔：垫铁必须避开孔位，孔下方悬空。' : '如底面也要加工，请改用「压板 + 垫铁」方案。',
      ]
    : [
        `薄板（厚 ${th} mm）：用左右压板压住毛坯边角，不要压到成品轮廓。`,
        '底下垫平行垫铁，螺栓 M8 对角交替锁紧，防止零件翘曲。',
        '压板高出工件顶面 16 mm，安全 Z 已自动抬高越过压板。',
        hasThrough ? '有通孔：垫铁必须避开孔位，孔下方悬空。' : '',
      ].filter(Boolean);

  return (
    <div className="mt-2 rounded-md border border-sky-200 bg-sky-50/70 p-2 text-[11px]">
      <div className="flex items-center justify-between gap-2">
        <span className="font-semibold text-sky-900 flex items-center gap-1">
          <Wrench className="w-3.5 h-3.5" /> 装夹向导
        </span>
        <span className="text-[10px] text-sky-700">
          {useVise ? '推荐：虎钳夹底' : '推荐：压板压边'}
        </span>
      </div>
      <ul className="mt-1 space-y-0.5 text-[10.5px] text-sky-900 leading-relaxed">
        {steps.map((s, i) => (
          <li key={i} className="flex items-start gap-1">
            <CheckCircle2 className="w-3 h-3 mt-[1px] shrink-0 text-sky-600" />
            <span>{s}</span>
          </li>
        ))}
      </ul>
      <div className="mt-1.5 flex items-center gap-2">
        <button
          type="button"
          onClick={applyRecommended}
          className="text-[10.5px] font-medium px-2 py-1 rounded bg-sky-700 text-white hover:bg-sky-800"
        >
          按向导一键布置装夹禁区
        </button>
        <span className="text-[10px] text-sky-700 flex items-center gap-1">
          <ShieldCheck className="w-3 h-3" />
          {hasFixture ? '已有装夹禁区，将替换成向导方案' : `毛坯 ${stockLen.toFixed(0)}×${stockW.toFixed(0)}×${th.toFixed(0)} mm`}
        </span>
      </div>
    </div>
  );
};
