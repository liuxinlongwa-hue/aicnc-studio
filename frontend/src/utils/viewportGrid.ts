/** 工作台网格与参照底面之间的微小间隙：防共面 Z-fighting，视觉上仍贴住底面 */
export const VIEWPORT_GRID_GAP = 0.05;

/** 相机低于参照底面超过该值时隐藏网格（从底下往上看时网格线会挡在底面前，看起来像「没有底」） */
export const VIEWPORT_GRID_HIDE_MARGIN = 1;

/** 只需要网格相关的 part 字段；has_body 可缺省（旧存档 / 旧 part 无此字段时按有实体处理） */
export interface ViewportGridPart {
  has_body?: boolean;
  thickness_z: number;
  stock_z: number;
  stock_top_allowance: number;
}

export interface ViewportGridPlacement {
  /** 参照底面（坐标系/零件/毛坯底）的 three.js 世界 Y */
  bottomY: number;
  /** GridHelper 的 position.y（参照底面再下 0.05mm） */
  y: number;
  /** 当前相机高度下是否应显示网格 */
  visible: boolean;
}

/**
 * 3D 视口工作台网格的摆放：
 * - 有实体（has_body !== false）：贴零件/毛坯底面，沿用 v0.9.74 的
 *   zBottomWorld = min(-thickness_z, stock_top_allowance - stock_z) 公式；
 * - 空文档 / 清空后（has_body === false）：没有实体与毛坯，网格贴到 XY 基准面 y=0
 *   （原点/基准面立方体底）。此时若继续用清空前的 thickness_z / stock_z，网格会沉在
 *   旧毛坯底面下（如 20mm），和坐标系脱节，看起来像「坐标系没粘着网格」。
 */
export function viewportGridPlacement(part: ViewportGridPart, cameraY: number): ViewportGridPlacement {
  const bottomY =
    part.has_body === false
      ? 0
      : Math.min(-part.thickness_z, part.stock_top_allowance - part.stock_z);
  return {
    bottomY,
    y: bottomY - VIEWPORT_GRID_GAP,
    visible: cameraY > bottomY - VIEWPORT_GRID_HIDE_MARGIN,
  };
}
