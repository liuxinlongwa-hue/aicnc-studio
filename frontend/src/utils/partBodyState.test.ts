import { describe, expect, it } from 'vitest';
import { hasEnabledBodyGeometry, inferHasBody, type BodyStateLike } from './partBodyState';

/** 清空全部后的原子状态：has_body/has_stock=false 但尺寸仍保留（与 handleClearAll 一致） */
const cleared: BodyStateLike = { has_body: false, features: [] };
const hole = { type: 'hole', enabled: true };
const pocket = { type: 'pocket', enabled: true };
const disabledPlaceholder = { type: 'hole', enabled: false };

describe('inferHasBody：清空后建模/拉伸的 has_body 自愈', () => {
  it('清空态（无特征）保持 has_body=false（真正的空白文档不能误恢复）', () => {
    const out = inferHasBody(cleared);
    expect(out).toBe(cleared);
    expect(out.has_body).toBe(false);
  });

  it('清空后 AI 建模返回启用特征、但 has_body 还是 false → 自动补回 true', () => {
    const afterAi = { has_body: false, features: [pocket, hole] };
    const out = inferHasBody(afterAi);
    expect(out.has_body).toBe(true);
    expect(out.features).toBe(afterAi.features);
    // 不就地改动入参
    expect(afterAi.has_body).toBe(false);
  });

  it('清空时 LLM 留下的「禁用占位特征」不算本体 → 仍保持 has_body=false', () => {
    const out = inferHasBody({ has_body: false, features: [disabledPlaceholder] });
    expect(out.has_body).toBe(false);
  });

  it('清空后 2D 草图拉伸出凸台/拉伸切除（启用特征）→ 补回 has_body=true', () => {
    const boss = { type: 'boss', enabled: true };
    expect(inferHasBody({ has_body: false, features: [boss] }).has_body).toBe(true);
    expect(inferHasBody({ has_body: false, features: [hole] }).has_body).toBe(true);
  });

  it('只有 top_face（飞面）或边倒角修饰不算「有本体」', () => {
    expect(inferHasBody({ has_body: false, features: [{ type: 'top_face' }] }).has_body).toBe(false);
    expect(inferHasBody({ has_body: false, features: [{ type: 'chamfer_edge' }] }).has_body).toBe(false);
    expect(inferHasBody({ has_body: false, features: [{ type: 'fillet_edge' }] }).has_body).toBe(false);
  });

  it('已 has_body=true 原样返回（同一引用，不产生无谓对象）', () => {
    const p = { has_body: true, features: [hole] };
    expect(inferHasBody(p)).toBe(p);
  });

  it('旧存档缺 has_body 字段：按原逻辑视作有实体，不改写', () => {
    const legacy = { features: [hole] };
    expect(inferHasBody(legacy)).toBe(legacy);
  });

  it('hasEnabledBodyGeometry：禁用占位/飞面不算，启用几何算', () => {
    expect(hasEnabledBodyGeometry({ features: [disabledPlaceholder] })).toBe(false);
    expect(hasEnabledBodyGeometry({ features: [{ type: 'top_face' }] })).toBe(false);
    expect(hasEnabledBodyGeometry({ features: [hole] })).toBe(true);
  });

  it('混合特征（飞面 + 禁用占位 + 启用型腔）→ 判为有本体', () => {
    const out = inferHasBody({ has_body: false, features: [{ type: 'top_face' }, disabledPlaceholder, pocket] });
    expect(out.has_body).toBe(true);
  });
});
