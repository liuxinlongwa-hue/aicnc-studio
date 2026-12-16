export type Pt2 = [number, number];

/** 用 Sutherland-Hodgman 把任意闭合多边形裁剪到矩形内；超边的圆形/轮廓只保留边界内部分。 */
export function clipPolygonToRect(
  points: Pt2[],
  xmin: number,
  ymin: number,
  xmax: number,
  ymax: number,
): Pt2[] {
  if (points.length < 3) return [];
  let poly: Pt2[] = points.map(([x, y]) => [x, y]);
  const clipEdge = (edge: 'left' | 'right' | 'bottom' | 'top') => {
    const inside = (p: Pt2) => {
      if (edge === 'left') return p[0] >= xmin;
      if (edge === 'right') return p[0] <= xmax;
      if (edge === 'bottom') return p[1] >= ymin;
      return p[1] <= ymax;
    };
    const intersect = (a: Pt2, b: Pt2): Pt2 => {
      if (edge === 'left' || edge === 'right') {
        const x = edge === 'left' ? xmin : xmax;
        const t = (x - a[0]) / (b[0] - a[0] || 1e-12);
        return [x, a[1] + (b[1] - a[1]) * t];
      }
      const y = edge === 'bottom' ? ymin : ymax;
      const t = (y - a[1]) / (b[1] - a[1] || 1e-12);
      return [a[0] + (b[0] - a[0]) * t, y];
    };
    const out: Pt2[] = [];
    for (let i = 0; i < poly.length; i++) {
      const cur = poly[i];
      const prev = poly[(i + poly.length - 1) % poly.length];
      const curIn = inside(cur);
      const prevIn = inside(prev);
      if (curIn) {
        if (!prevIn) out.push(intersect(prev, cur));
        out.push(cur);
      } else if (prevIn) {
        out.push(intersect(prev, cur));
      }
    }
    poly = out;
  };
  clipEdge('left');
  clipEdge('right');
  clipEdge('bottom');
  clipEdge('top');
  return poly.length >= 3 ? poly : [];
}
