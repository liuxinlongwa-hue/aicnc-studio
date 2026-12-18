/**
 * 3D 本体标志（has_body）自愈：
 * 清空全部会把 has_body / has_stock 置 false 并保留原尺寸；之后 AI 建模或 2D 草图拉伸出
 * 启用特征时，若后端/旧存档漏把 has_body 置回 true，Viewport3D 会按「空坐标系（待草图拉伸）」
 * 渲染（has_body !== false 才画实体）→ 用户看到「AI 说建了但看不到」。
 */

/** 不是「会生成 3D 实体」的特征类型：top_face 只是飞面工序，chamfer_edge / fillet_edge 只是边修饰 */
const NON_BODY_FEATURE_TYPES: ReadonlySet<string> = new Set([
  'top_face',
  'chamfer_edge',
  'fillet_edge',
]);

export interface BodyStateLike {
  has_body?: boolean;
  features?: ReadonlyArray<{ type: string; enabled?: boolean }> | null;
}

/** 是否存在真正会生成 3D 实体的启用特征（清空后残留的禁用占位特征不算） */
export function hasEnabledBodyGeometry(part: BodyStateLike): boolean {
  return (part.features ?? []).some(
    (f) => f.enabled !== false && !NON_BODY_FEATURE_TYPES.has(f.type),
  );
}

/**
 * 只要 part 里存在启用的实体几何特征，has_body=false 就是矛盾状态 → 确定性补回 true。
 * 真正的空白文档（无启用几何特征 / 只有禁用占位）保持 false 不变。
 */
export function inferHasBody<T extends BodyStateLike>(part: T): T {
  if (part.has_body !== false) return part;
  if (!hasEnabledBodyGeometry(part)) return part;
  return { ...part, has_body: true };
}
