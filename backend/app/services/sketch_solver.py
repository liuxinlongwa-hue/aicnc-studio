"""2D 草图几何约束求解器（v1）

支持：horizontal(水平) / vertical(垂直) / parallel(平行) / perpendicular(垂直90°) /
     equal_length(等长) / concentric(同心) / coincident(重合) / tangent(相切)

实现：不动点迭代（3 轮），逐条把后面的图元投到约束上。够用即可，不做完整牛顿求解。
"""
from __future__ import annotations

import math

from app.models.schemas import PartModel, SketchEntity

_LINE_KINDS = ("line", "centerline")


def _is_line(e: SketchEntity) -> bool:
    return e.kind in _LINE_KINDS and e.x1 is not None and e.y1 is not None and e.x2 is not None and e.y2 is not None


def _center(e: SketchEntity):
    if e.kind == "circle":
        return (e.cx, e.cy)
    if e.kind == "arc":
        return (e.cx, e.cy)
    return None


def _dist(a, b) -> float:
    return math.hypot(a[0] - b[0], a[1] - b[1])


def _apply_one(part: PartModel, c) -> str | None:
    by = {e.id: e for e in part.sketch_entities}
    a = by.get(c.a)
    b = by.get(c.b) if getattr(c, "b", None) else None
    if a is None:
        return f"约束 {c.id}: 找不到图元 {c.a}"
    k = c.kind

    if k == "horizontal":
        if not _is_line(a): return f"水平约束 {c.id}: {a.id} 不是直线"
        a.y2 = a.y1
        return None
    if k == "vertical":
        if not _is_line(a): return f"垂直约束 {c.id}: {a.id} 不是直线"
        a.x2 = a.x1
        return None

    if b is None:
        return f"约束 {c.id}({k}): 需要两个图元"

    if k in ("parallel", "perpendicular", "equal_length"):
        if not (_is_line(a) and _is_line(b)):
            return f"约束 {c.id}({k}): 需要两条直线"
        ang_a = math.atan2(a.y2 - a.y1, a.x2 - a.x1)
        mx = (b.x1 + b.x2) / 2.0
        my = (b.y1 + b.y2) / 2.0
        half = math.hypot(b.x2 - b.x1, b.y2 - b.y1) / 2.0
        if k == "equal_length":
            la = math.hypot(a.x2 - a.x1, a.y2 - a.y1)
            if la < 1e-6: return None
            ang = math.atan2(b.y2 - b.y1, b.x2 - b.x1)
            h = la / 2.0
            b.x1, b.y1 = mx - h * math.cos(ang), my - h * math.sin(ang)
            b.x2, b.y2 = mx + h * math.cos(ang), my + h * math.sin(ang)
            return None
        ang = ang_a + (math.pi / 2.0 if k == "perpendicular" else 0.0)
        if half < 1e-6: return None
        b.x1, b.y1 = mx - half * math.cos(ang), my - half * math.sin(ang)
        b.x2, b.y2 = mx + half * math.cos(ang), my + half * math.sin(ang)
        return None

    if k == "concentric":
        ca, cb = _center(a), _center(b)
        if ca is None or cb is None: return f"同心约束 {c.id}: 需要两个圆/圆弧"
        b.cx, b.cy = a.cx, a.cy
        return None

    if k == "coincident":
        if _is_line(a) and _is_line(b):
            pa = [(a.x1, a.y1), (a.x2, a.y2)]
            pb = [(b.x1, b.y1), (b.x2, b.y2)]
            # 取最近的一对端点，把 b 的端点移到 a 的端点
            best = min(((i, j) for i in range(2) for j in range(2)), key=lambda ij: _dist(pa[ij[0]], pb[ij[1]]))
            tx, ty = pa[best[0]]
            if best[1] == 0: b.x1, b.y1 = tx, ty
            else: b.x2, b.y2 = tx, ty
            return None
        ca, cb = _center(a), _center(b)
        if ca and cb: b.cx, b.cy = a.cx, a.cy; return None
        return f"重合约束 {c.id}: 需要两条直线或两个圆"

    if k == "tangent":
        ln, ci = (a, b) if _is_line(a) else (b, a)
        if not _is_line(ln) or _center(ci) is None:
            return f"相切约束 {c.id}: 需要 直线+圆(弧)"
        cx, cy = ci.cx, ci.cy
        dx, dy = ln.x2 - ln.x1, ln.y2 - ln.y1
        L = math.hypot(dx, dy)
        if L < 1e-6: return None
        nx, ny = -dy / L, dx / L            # 单位法向
        # 圆心到直线的有符号距离
        sd = (cx - ln.x1) * nx + (cy - ln.y1) * ny
        r = ci.radius if ci.radius is not None else (ci.diameter or 2.0) / 2.0
        target = r if sd >= 0 else -r
        shift = sd - target   # 线沿法向平移 s 后 sd 变为 sd - s → 取 s = sd - target 使其等于 target
        ln.x1 += nx * shift; ln.y1 += ny * shift
        ln.x2 += nx * shift; ln.y2 += ny * shift
        return None

    return f"未知约束类型: {k}"


def solve_sketch_constraints(part: PartModel, passes: int = 3):
    """按 part.sketch_constraints 调整草图图元。返回 (新 part, 说明列表)。"""
    cons = getattr(part, "sketch_constraints", None) or []
    if not cons:
        return part, []
    out = part.model_copy(deep=True)
    notes: list[str] = []
    ok_n = 0
    for _ in range(max(1, passes)):
        for c in cons:
            try:
                err = _apply_one(out, c)
            except Exception as exc:  # noqa: BLE001
                err = f"约束 {c.id} 求解出错: {exc}"
            if err:
                if err not in notes: notes.append(err)
            else:
                ok_n += 1
    if ok_n:
        notes.append(f"草图约束求解：已应用 {len(cons)} 条约束（迭代 {passes} 轮）")
    return out, notes
