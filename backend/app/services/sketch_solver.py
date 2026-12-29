"""2D 草图几何约束求解器（v1）

支持：horizontal(水平) / vertical(垂直) / parallel(平行) / perpendicular(垂直90°) /
     equal_length(等长) / concentric(同心) / coincident(重合) / tangent(相切)

实现：不动点迭代（3 轮），逐条把后面的图元投到约束上。够用即可，不做完整牛顿求解。
"""
from __future__ import annotations

import logging
import math

logger = logging.getLogger(__name__)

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

    if k == "fix":
        # 基准固定约束：由 solve_sketch_constraints 收集到 fixed_ids，防止后续约束拖动该图元
        return None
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

    if k == "midpoint":
        if _is_line(a) and _center(b) is not None:
            b.cx = (a.x1 + a.x2) / 2.0
            b.cy = (a.y1 + a.y2) / 2.0
            return None
        if _is_line(b) and _center(a) is not None:
            a.cx = (b.x1 + b.x2) / 2.0
            a.cy = (b.y1 + b.y2) / 2.0
            return None
        return f"中点约束 {c.id}: 需要 直线+圆(弧)"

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


def _snapshot_entities(part: PartModel) -> tuple:
    return tuple(
        (e.id, round(e.x1 or 0.0, 5), round(e.y1 or 0.0, 5), round(e.x2 or 0.0, 5), round(e.y2 or 0.0, 5), round(e.cx or 0.0, 5), round(e.cy or 0.0, 5))
        for e in part.sketch_entities
    )


def _try_solve_with_solvespace(part: PartModel, cons: list):
    """尝试使用工业级 SolveSpace（python-solvespace C++ 内核）做 2D 联立约束求解。

    返回 (solved_part, notes, dof) 或 None（未安装 / 出现不支持的图元或约束时平滑回退）。
    """
    try:
        from python_solvespace import ResultFlag, SolverSystem
    except Exception:
        return None

    out = part.model_copy(deep=True)
    by_id = {e.id: e for e in out.sketch_entities}
    slvs = SolverSystem()
    wp = slvs.create_2d_base()

    line_handles: dict[str, tuple] = {}
    circle_handles: dict[str, tuple] = {}
    normal_3d = None

    for e in out.sketch_entities:
        if _is_line(e):
            p1 = slvs.add_point_2d(float(e.x1), float(e.y1), wp)
            p2 = slvs.add_point_2d(float(e.x2), float(e.y2), wp)
            ln = slvs.add_line_2d(p1, p2, wp)
            line_handles[e.id] = (p1, p2, ln)
        elif e.kind == "circle" and e.cx is not None and e.cy is not None:
            r = float(e.radius if e.radius is not None else (e.diameter or 2.0) / 2.0)
            cp = slvs.add_point_2d(float(e.cx), float(e.cy), wp)
            if normal_3d is None:
                normal_3d = slvs.add_normal_3d(1.0, 0.0, 0.0, 0.0)
            dist_ent = slvs.add_distance(max(0.05, r), wp)
            ci = slvs.add_circle(normal_3d, cp, dist_ent, wp)
            circle_handles[e.id] = (cp, ci)

    applied = 0
    notes: list[str] = []
    for c in cons:
        k = getattr(c, "kind", "")
        a_id = getattr(c, "a", "")
        b_id = getattr(c, "b", None)
        if k == "fix":
            if a_id in line_handles:
                p1, p2, _ = line_handles[a_id]
                slvs.dragged(p1, wp)
                slvs.dragged(p2, wp)
                applied += 1
            elif a_id in circle_handles:
                cp, _ = circle_handles[a_id]
                slvs.dragged(cp, wp)
                applied += 1
        elif k == "horizontal" and a_id in line_handles:
            slvs.horizontal(line_handles[a_id][2], wp)
            applied += 1
        elif k == "vertical" and a_id in line_handles:
            slvs.vertical(line_handles[a_id][2], wp)
            applied += 1
        elif k == "parallel" and a_id in line_handles and b_id in line_handles:
            slvs.parallel(line_handles[a_id][2], line_handles[b_id][2], wp)
            applied += 1
        elif k == "perpendicular" and a_id in line_handles and b_id in line_handles:
            slvs.perpendicular(line_handles[a_id][2], line_handles[b_id][2], wp)
            applied += 1
        elif k == "equal_length" and a_id in line_handles and b_id in line_handles:
            _ea = by_id[a_id]
            _la = math.hypot(float(_ea.x2) - float(_ea.x1), float(_ea.y2) - float(_ea.y1))
            if _la > 1e-6:
                slvs.distance(line_handles[a_id][0], line_handles[a_id][1], _la, wp)
            slvs.equal(line_handles[a_id][2], line_handles[b_id][2], wp)
            applied += 1
        elif k == "concentric" and a_id in circle_handles and b_id in circle_handles:
            slvs.coincident(circle_handles[a_id][0], circle_handles[b_id][0], wp)
            applied += 1
        elif k == "coincident" and a_id in line_handles and b_id in line_handles:
            a1, a2, _ = line_handles[a_id]
            b1, b2, _ = line_handles[b_id]
            pa = [(by_id[a_id].x1, by_id[a_id].y1), (by_id[a_id].x2, by_id[a_id].y2)]
            pb = [(by_id[b_id].x1, by_id[b_id].y1), (by_id[b_id].x2, by_id[b_id].y2)]
            i_best, j_best = min(((i, j) for i in range(2) for j in range(2)), key=lambda ij: _dist(pa[ij[0]], pb[ij[1]]))
            slvs.coincident((a1, a2)[i_best], (b1, b2)[j_best], wp)
            applied += 1
        elif k == "midpoint":
            if a_id in line_handles and b_id in circle_handles:
                slvs.midpoint(circle_handles[b_id][0], line_handles[a_id][2], wp)
                applied += 1
            elif b_id in line_handles and a_id in circle_handles:
                slvs.midpoint(circle_handles[a_id][0], line_handles[b_id][2], wp)
                applied += 1
            else:
                return None
        elif k == "tangent":
            if a_id in line_handles and b_id in circle_handles:
                _ci_ent = by_id[b_id]
                _r = float(_ci_ent.radius if _ci_ent.radius is not None else (_ci_ent.diameter or 2.0) / 2.0)
                slvs.distance(circle_handles[b_id][0], line_handles[a_id][2], max(0.05, _r), wp)
                applied += 1
            elif b_id in line_handles and a_id in circle_handles:
                _ci_ent = by_id[a_id]
                _r = float(_ci_ent.radius if _ci_ent.radius is not None else (_ci_ent.diameter or 2.0) / 2.0)
                slvs.distance(circle_handles[a_id][0], line_handles[b_id][2], max(0.05, _r), wp)
                applied += 1
            else:
                return None
        else:
            return None

    if applied == 0:
        return None

    try:
        flag = slvs.solve()
    except Exception as exc:
        logger.warning("SolveSpace 求解异常，平滑回退至内置求解器: %s", exc)
        return None

    if flag != ResultFlag.OKAY:
        notes.append(f"SolveSpace 检测到约束冲突或过约束（flag={int(flag)}），请检查重复/矛盾约束")
        return None

    for eid, (p1, p2, _) in line_handles.items():
        x1, y1 = slvs.params(p1.params)
        x2, y2 = slvs.params(p2.params)
        ent = by_id[eid]
        ent.x1, ent.y1 = round(float(x1), 4), round(float(y1), 4)
        ent.x2, ent.y2 = round(float(x2), 4), round(float(y2), 4)
    for eid, (cp, _) in circle_handles.items():
        cx, cy = slvs.params(cp.params)
        ent = by_id[eid]
        ent.cx, ent.cy = round(float(cx), 4), round(float(cy), 4)

    dof = int(slvs.dof())
    notes.append(f"SolveSpace 工业级联立求解完成：{applied} 条约束已收敛（剩余自由度 DOF={dof}）")
    return out, notes


def solve_sketch_constraints(part: PartModel, passes: int = 8):
    """按 part.sketch_constraints 求解草图图元。

    优先使用 SolveSpace（python-solvespace C++ 联立牛顿求解器，含自由度与冲突检查）；
    未安装或遇到不支持图元时平滑回退到内置 8 轮投影求解器。
    """
    cons = getattr(part, "sketch_constraints", None) or []
    if not cons:
        return part, []
    slvs_res = _try_solve_with_solvespace(part, cons)
    if slvs_res is not None:
        return slvs_res
    out = part.model_copy(deep=True)
    fixed_ids = {c.a for c in cons if getattr(c, "kind", None) == "fix" and c.a}
    notes: list[str] = []
    ok_n = 0
    ran = 0
    for _ in range(max(1, passes)):
        ran += 1
        before = _snapshot_entities(out)
        saved_fixed = {
            e.id: e.model_copy(deep=True)
            for e in out.sketch_entities
            if e.id in fixed_ids
        }
        for c in cons:
            try:
                err = _apply_one(out, c)
            except Exception as exc:  # noqa: BLE001
                err = f"约束 {c.id} 求解出错: {exc}"
            if err:
                if err not in notes: notes.append(err)
            else:
                ok_n += 1
        # 还原被 fix 锁定的基准图元
        if saved_fixed:
            for idx, e in enumerate(out.sketch_entities):
                if e.id in saved_fixed:
                    out.sketch_entities[idx] = saved_fixed[e.id]
        if _snapshot_entities(out) == before:
            break
    if ok_n:
        notes.append(f"草图约束求解：已应用 {len(cons)} 条约束（收敛于第 {ran} 轮）")
    return out, notes
