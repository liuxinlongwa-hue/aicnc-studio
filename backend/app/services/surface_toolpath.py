"""3D 曲面高度场、等高线提取与多边形矩形裁剪辅助（从 cam_engine.py 抽离）。"""
from __future__ import annotations

import math

from app.models.schemas import PartModel
from app.services.arc_sampling import smooth_arc_polygon

def _part_surface_triangles(part: PartModel):
    """3D 曲面三角网格：优先用导入的 custom_mesh_positions，没有则用统一内核 solid_kernel 的 OCC 三角化。

    这样 revolve / sweep / loft / shell 等 3D 建模特征也能直接生成 3D 曲面（高度场）刀路。
    返回 (N,3,3) numpy 数组或 None。
    """
    import numpy as np

    vals = part.custom_mesh_positions or []
    if len(vals) >= 9:
        return np.asarray(vals[: len(vals) // 9 * 9], dtype=float).reshape(-1, 3, 3)
    try:
        from app.services.solid_kernel import HAS_OCP, tessellate_part

        if not HAS_OCP:
            return None
        mesh = tessellate_part(part, 0.2)
        if not mesh.get("available"):
            return None
        pos = np.asarray(mesh.get("positions") or [], dtype=float).reshape(-1, 3)
        idx = np.asarray(mesh.get("indices") or [], dtype=int).reshape(-1, 3)
        if len(idx) == 0:
            return None
        return pos[idx]
    except Exception:
        return None


def _has_surface_mesh(part: PartModel) -> bool:
    """是否存在可用的 3D 曲面网格（导入网格 或 内核三角化）。"""
    if part.custom_mesh_positions and len(part.custom_mesh_positions) >= 9:
        return True
    try:
        from app.services.solid_kernel import HAS_OCP

        return bool(HAS_OCP)
    except Exception:
        return False


def _surface_heightfield(part: PartModel, step: float):
    """把导入的三角网格 (custom_mesh_positions) 投影成顶部高度场，用于 3D 自由曲面精加工。

    返回 (xs, ys, h) 或 None；h[j,i] 为该 (x,y) 的顶面 Z（未覆盖处为 -1e9）。
    只做 Z 向高度场近似：适合 3D 打印件/自由曲面岛台等单值顶面，不适合倒扣/多值曲面。
    """
    import numpy as np

    arr = _part_surface_triangles(part)
    if arr is None:
        return None
    lx, ly = max(part.length_x, 1e-3), max(part.width_y, 1e-3)
    step = max(0.15, float(step))
    nx = max(2, min(420, int(round(lx / step)) + 1))
    ny = max(2, min(420, int(round(ly / step)) + 1))
    xs = np.linspace(0.0, lx, nx)
    ys = np.linspace(0.0, ly, ny)
    h = np.full((ny, nx), -1e9, dtype=float)
    for t in arr:
        x1, y1, z1 = t[0]
        x2, y2, z2 = t[1]
        x3, y3, z3 = t[2]
        xmin, xmax = min(x1, x2, x3), max(x1, x2, x3)
        ymin, ymax = min(y1, y2, y3), max(y1, y2, y3)
        ix0 = max(0, int(np.searchsorted(xs, xmin, side="left")) - 1)
        ix1 = min(nx, int(np.searchsorted(xs, xmax, side="right")) + 1)
        iy0 = max(0, int(np.searchsorted(ys, ymin, side="left")) - 1)
        iy1 = min(ny, int(np.searchsorted(ys, ymax, side="right")) + 1)
        if ix1 <= ix0 or iy1 <= iy0:
            continue
        denom = (y2 - y3) * (x1 - x3) + (x3 - x2) * (y1 - y3)
        if abs(denom) < 1e-12:
            continue
        X = xs[ix0:ix1][None, :]
        Y = ys[iy0:iy1][:, None]
        a = ((y2 - y3) * (X - x3) + (x3 - x2) * (Y - y3)) / denom
        b = ((y3 - y1) * (X - x3) + (x1 - x3) * (Y - y3)) / denom
        c = 1.0 - a - b
        mask = (a >= -1e-6) & (b >= -1e-6) & (c >= -1e-6)
        if not mask.any():
            continue
        z = a * z1 + b * z2 + c * z3
        sub = h[iy0:iy1, ix0:ix1]
        np.maximum(sub, np.where(mask, z, -1e9), out=sub)
    return xs, ys, h


def _marching_squares_contours(xs, ys, h, z):
    """高度场在指定 Z 平面上的等高线（折线集合）。用于 surface_waterline 等高精加工。"""
    ny, nx = h.shape
    segs = []
    for j in range(ny - 1):
        for i in range(nx - 1):
            v00 = float(h[j, i])
            v10 = float(h[j, i + 1])
            v11 = float(h[j + 1, i + 1])
            v01 = float(h[j + 1, i])
            if min(v00, v10, v11, v01) < -1e8:
                continue
            pts = []
            edges = (
                (v00, v10, xs[i], ys[j], xs[i + 1], ys[j]),
                (v10, v11, xs[i + 1], ys[j], xs[i + 1], ys[j + 1]),
                (v01, v11, xs[i], ys[j + 1], xs[i + 1], ys[j + 1]),
                (v00, v01, xs[i], ys[j], xs[i], ys[j + 1]),
            )
            for va, vb, ax, ay, bx, by in edges:
                if (va >= z) != (vb >= z):
                    t = (z - va) / (vb - va) if vb != va else 0.5
                    pts.append((round(float(ax + t * (bx - ax)), 3), round(float(ay + t * (by - ay)), 3)))
            if len(pts) == 2:
                segs.append((pts[0], pts[1]))
            elif len(pts) == 4:
                segs.append((pts[0], pts[1]))
                segs.append((pts[2], pts[3]))
    if not segs:
        return []
    from collections import defaultdict, deque

    adj = defaultdict(list)
    for idx, (a, b) in enumerate(segs):
        adj[a].append((idx, b))
        adj[b].append((idx, a))
    used = [False] * len(segs)
    polylines = []
    for i in range(len(segs)):
        if used[i]:
            continue
        used[i] = True
        a, b = segs[i]
        chain = deque([a, b])
        while True:
            nxt = None
            for j2, other in adj.get(chain[-1], []):
                if not used[j2]:
                    nxt = (j2, other)
                    break
            if nxt is None:
                break
            used[nxt[0]] = True
            chain.append(nxt[1])
        while True:
            nxt = None
            for j2, other in adj.get(chain[0], []):
                if not used[j2]:
                    nxt = (j2, other)
                    break
            if nxt is None:
                break
            used[nxt[0]] = True
            chain.appendleft(nxt[1])
        if len(chain) >= 2:
            polylines.append(list(chain))
    return polylines


def _depth_layer_zs(z_bottom: float, ap: float, z_top: float = 0.0) -> list[float]:
    """统一的 Z 分层（cam_engine 全部分支共用）。

    从 z_top 往下按 ap 切分，**最后一层精确落到 z_bottom**。
    禁止再写 ceil(depth / max(ap, 0.4)) 这类「分母被钳过 → 层数变少 → 没切到底」的公式
    （v0.9.54 的 FluidNC step_down=0.17 大孔只切到 -3.2 就是它造成的）。
    """
    total = max(0.0, z_top - z_bottom)
    if total <= 1e-9:
        return [round(z_bottom, 3)]
    n = max(1, int(math.ceil(total / max(ap, 1e-6))))
    return [round(z_top - total * i / n, 3) for i in range(1, n + 1)]




def _clip_poly_rect(points: list, lx: float, ly: float) -> list:
    """用 Shapely 把 polygon 裁到工件矩形 [0,lx]×[0,ly]（统一几何内核第一步）。

    裁剪后对仍然「像圆弧」的边界段做圆拟合 + 弦高 ≤0.01mm 的自适应重采样：
    64 点低分辨率圆被裁后单弦弦高约 0.03mm（半径越大越夸张）→ 仿真边界锯齿；
    只平滑弧段（含弧与裁剪直边的桥接点），工件边界直边与尖角保持原样。
    """
    try:
        from shapely.geometry import Polygon as _SP, box as _sbox
        g = _SP([(float(p[0]), float(p[1])) for p in points]).intersection(_sbox(0.0, 0.0, lx, ly))
        if g.geom_type == "MultiPolygon" and not g.is_empty:
            g = max(g.geoms, key=lambda q: q.area)
        if g.geom_type == "Polygon" and not g.is_empty:
            coords = [[float(x), float(y)] for x, y in list(g.exterior.coords)[:-1]]
            try:
                _sm = smooth_arc_polygon(coords, (0.0, 0.0, float(lx), float(ly)))
                if _sm and len(_sm) >= 3:
                    _sg = _SP([(float(q[0]), float(q[1])) for q in _sm])
                    # 平滑只允许小幅改变面积（防止误拟合成别的形状）
                    if _sg.is_valid and g.area > 1e-9 and 0.97 * g.area <= _sg.area <= 1.03 * g.area:
                        coords = _sm
            except Exception:
                pass
            return coords
        return []
    except Exception:
        return points

