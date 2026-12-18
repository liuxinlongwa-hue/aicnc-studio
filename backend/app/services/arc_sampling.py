"""圆弧 → 折线 的弦高自适应采样 / 弧段平滑（cam_engine、cad_compiler 共用）。

背景：刀路里圆弧只能用直线段或圆弧指令近似；如果圆/弧被固定 64 点之类的低分辨率
折线代替，弦高（弧中点到弦的距离）在半径 24 时约 0.03mm、半径 60 时约 0.07mm，
仿真里圆弧边界会表现为肉眼可见的锯齿。

统一契约：所有圆/弧的折线离散，弦高 ≤ ARC_CHORD_TOL_MM（0.01mm）。
  θ = 2·acos(1 - tol / r)   （一段弦对应的圆心角）
  n = ceil(sweep / θ)
"""
from __future__ import annotations

import math
from typing import Iterable, Sequence

ARC_CHORD_TOL_MM = 0.01
MAX_ARC_SEGMENTS = 4096

# ── 裁剪后弧段平滑（只在几何上像圆弧时才动，不碰折线/尖角） ──
_MIN_TURN_RAD = math.radians(0.3)     # 小于它当直边顶点（不参与圆弧拟合）
_MAX_TURN_RAD = math.radians(35.0)    # 大于它当尖角（保留原角，不磨圆）
_MIN_RUN_VERTICES = 4                  # 至少 4 个顶点（3 条边）才认作弧
_MIN_RUN_SWEEP_RAD = math.radians(8.0)
_FIT_MAX_RESID_MM = 0.03
_CLOSED_RING_MIN_VERTICES = 32         # 整圈都是小转角时才认作圆（排除用户画的正 24 边形）


def arc_segment_count(
    radius: float,
    sweep_rad: float = math.pi * 2.0,
    chord_tol: float = ARC_CHORD_TOL_MM,
) -> int:
    """按弦高容差求圆心角 sweep_rad 的圆弧至少需要多少段。"""
    r = max(abs(float(radius)), 1e-6)
    tol = max(1e-4, min(float(chord_tol), r * 0.5))
    step = 2.0 * math.acos(max(-1.0, min(1.0, 1.0 - tol / r)))
    sweep = abs(float(sweep_rad))
    if sweep < 1e-12:
        return 1
    return max(1, min(MAX_ARC_SEGMENTS, int(math.ceil(sweep / max(step, 1e-9)))))


def circle_points(
    cx: float,
    cy: float,
    radius: float,
    chord_tol: float = ARC_CHORD_TOL_MM,
) -> list[tuple[float, float]]:
    """圆按弦高容差自适应采样为闭合多边形顶点（不重复首点，从 0° 逆时针）。"""
    r = max(0.01, float(radius))
    n = arc_segment_count(r, math.pi * 2.0, chord_tol)
    return [
        (float(cx) + r * math.cos(2.0 * math.pi * i / n), float(cy) + r * math.sin(2.0 * math.pi * i / n))
        for i in range(n)
    ]


def round_quad_segs(radius: float, chord_tol: float = ARC_CHORD_TOL_MM) -> int:
    """Shapely buffer(join_style='round') 的 quad_segs：每 90° 细分段数，同样按弦高容差。"""
    return max(4, min(128, arc_segment_count(radius, math.pi / 2.0, chord_tol)))


def _dedupe(points: Sequence[Sequence[float]], eps: float = 1e-9) -> list[tuple[float, float]]:
    out: list[tuple[float, float]] = []
    for p in points:
        q = (float(p[0]), float(p[1]))
        if not out or math.hypot(q[0] - out[-1][0], q[1] - out[-1][1]) > eps:
            out.append(q)
    if len(out) > 1 and math.hypot(out[0][0] - out[-1][0], out[0][1] - out[-1][1]) <= eps:
        out.pop()
    return out


def _turn_angle(a: tuple[float, float], b: tuple[float, float], c: tuple[float, float]) -> float:
    v1x, v1y = b[0] - a[0], b[1] - a[1]
    v2x, v2y = c[0] - b[0], c[1] - b[1]
    return math.atan2(v1x * v2y - v1y * v2x, v1x * v2x + v1y * v2y)


def _fit_circle(points: Sequence[tuple[float, float]]) -> tuple[float, float, float, float] | None:
    """最小二乘（Kasa）圆拟合；返回 (cx, cy, r, 最大径向残差)。"""
    n = len(points)
    if n < 3:
        return None
    mx = sum(p[0] for p in points) / n
    my = sum(p[1] for p in points) / n
    sxx = sum((p[0] - mx) ** 2 for p in points)
    syy = sum((p[1] - my) ** 2 for p in points)
    sxy = sum((p[0] - mx) * (p[1] - my) for p in points)
    sxz = sum((p[0] - mx) * ((p[0] - mx) ** 2 + (p[1] - my) ** 2) for p in points)
    syz = sum((p[1] - my) * ((p[0] - mx) ** 2 + (p[1] - my) ** 2) for p in points)
    det = sxx * syy - sxy * sxy
    if abs(det) < 1e-12:
        return None
    ax = 0.5 * (sxz * syy - syz * sxy) / det
    ay = 0.5 * (syz * sxx - sxz * sxy) / det
    cx, cy = mx + ax, my + ay
    dists = [math.hypot(p[0] - cx, p[1] - cy) for p in points]
    r = sum(dists) / n
    if r < 1e-6 or not math.isfinite(r):
        return None
    return cx, cy, r, max(abs(d - r) for d in dists)


def _angle_sweep(a0: float, a1: float, positive: bool) -> float:
    """把 a1-a0 规范到与转向一致的方向（positive=逆时针，负角=顺时针）。"""
    delta = a1 - a0
    if positive:
        while delta <= 0.0:
            delta += math.pi * 2.0
    else:
        while delta >= 0.0:
            delta -= math.pi * 2.0
    return delta


def _resample_arc_run(
    pts: list[tuple[float, float]],
    i0: int,
    i1: int,
    positive: bool,
    chord_tol: float,
) -> tuple[list[tuple[float, float]], float, float, float] | None:
    """对一个『弧顶点』连续段（含首尾）做圆拟合 + 弦高自适应重采样。

    返回 (重采样点列, cx, cy, r)；不像圆弧/拟合失败返回 None。
    """
    run = pts[i0 : i1 + 1]
    if len(run) < _MIN_RUN_VERTICES:
        return None
    fit = _fit_circle(run)
    if fit is None:
        return None
    cx, cy, r, resid = fit
    if resid > _FIT_MAX_RESID_MM:
        return None
    a0 = math.atan2(run[0][1] - cy, run[0][0] - cx)
    a1 = math.atan2(run[-1][1] - cy, run[-1][0] - cx)
    delta = _angle_sweep(a0, a1, positive)
    if abs(delta) < _MIN_RUN_SWEEP_RAD:
        return None
    # 弧段扫角应由内部各顶点的小转角累加得到（容差 25% 防止把整圈/异常拟合当弧）
    turn_sum = sum(abs(_turn_angle(pts[t - 1], pts[t], pts[t + 1])) for t in range(i0 + 1, i1))
    if i1 - i0 >= 2:
        turn_sum += 0.5 * abs(_turn_angle(pts[i0], pts[i0 + 1], pts[i0 + 2]))
        turn_sum += 0.5 * abs(_turn_angle(pts[i1 - 2], pts[i1 - 1], pts[i1]))
    if turn_sum > 0.0 and (abs(delta) < turn_sum * 0.75 or abs(delta) > turn_sum * 1.25):
        return None
    n_new = arc_segment_count(r, delta, chord_tol)
    if n_new < 2:
        return None
    out: list[tuple[float, float]] = [run[0]]
    for k in range(1, n_new):
        th = a0 + delta * (k / n_new)
        out.append((cx + r * math.cos(th), cy + r * math.sin(th)))
    out.append(run[-1])
    return out, cx, cy, r


def _arc_bridge(
    cx: float,
    cy: float,
    r: float,
    pa: tuple[float, float],
    pb: tuple[float, float],
    positive: bool,
    chord_tol: float,
) -> list[tuple[float, float]] | None:
    """从 pa 到 pb 的短圆弧（不含端点）按弦高采样；只接受 ≤60° 的小桥接段。"""
    a0 = math.atan2(pa[1] - cy, pa[0] - cx)
    a1 = math.atan2(pb[1] - cy, pb[0] - cx)
    delta = _angle_sweep(a0, a1, positive)
    if abs(delta) > math.radians(60.0):
        return None
    if abs(delta) < 1e-9:
        return []
    n = arc_segment_count(r, delta, chord_tol)
    if n < 2:
        return []
    return [(cx + r * math.cos(a0 + delta * k / n), cy + r * math.sin(a0 + delta * k / n)) for k in range(1, n)]


def _split_long_edges(smooth: list[bool], pts: list[tuple[float, float]]) -> list[bool]:
    """全圈都是小转角时（圆角矩形/长槽），用明显偏长的直边端点打断，便于逐段拟合圆弧。"""
    n = len(pts)
    lens = [math.hypot(pts[(i + 1) % n][0] - pts[i][0], pts[(i + 1) % n][1] - pts[i][1]) for i in range(n)]
    med = sorted(lens)[n // 2] if lens else 0.0
    if med <= 0.0:
        return smooth
    long_edges = [i for i, ln in enumerate(lens) if ln > max(3.0 * med, 1e-6)]
    if not long_edges:
        return smooth
    out = list(smooth)
    for i in long_edges:
        out[i] = False
        out[(i + 1) % n] = False
    return out


def _inside(q: tuple[float, float], bounds: tuple[float, float, float, float] | None) -> bool:
    if bounds is None:
        return True
    return bounds[0] - 1e-4 <= q[0] <= bounds[2] + 1e-4 and bounds[1] - 1e-4 <= q[1] <= bounds[3] + 1e-4


def smooth_arc_polygon(
    points: Iterable[Sequence[float]],
    bounds: tuple[float, float, float, float] | None = None,
    chord_tol: float = ARC_CHORD_TOL_MM,
) -> list[list[float]]:
    """把闭合多边形里『连续小转角的圆弧段』用拟合圆按弦高重采样（只平滑弧，尖角/直边保留）。

    - 只在拟合圆残差 ≤0.03mm 且扫角与转角累加一致时才替换该段；
    - 与圆弧段相邻的尖角点若也落在拟合圆上，会在尖角与该弧段之间补上桥接圆弧点；
    - bounds=(xmin, ymin, xmax, ymax) 时新采样点必须仍在边界内，否则放弃该段；
    - 不是弧的多边形（三角形 / 六边形 / 星形 / 普通折线）原样返回。

    返回值与输入同构（list[list[float]]，不重复首点）。
    """
    pts = _dedupe(points or [])
    n = len(pts)
    if n < 4:
        return [[p[0], p[1]] for p in pts]

    turns = [_turn_angle(pts[i - 1], pts[i], pts[(i + 1) % n]) for i in range(n)]
    smooth = [_MIN_TURN_RAD < abs(t) <= _MAX_TURN_RAD for t in turns]

    if all(smooth):
        smooth = _split_long_edges(smooth, pts)

    if all(smooth):
        # 整圈都是小转角：只对 >=32 点的圆（高分辨圆/圆弧闭环）尝试；
        # 用户的正 24 边形（15° 转角，max 24 边）不走这里，避免把多边形变成圆。
        if n < _CLOSED_RING_MIN_VERTICES:
            return [[p[0], p[1]] for p in pts]
        fit = _fit_circle(pts)
        if fit is None:
            return [[p[0], p[1]] for p in pts]
        cx, cy, r, resid = fit
        if resid > _FIT_MAX_RESID_MM:
            return [[p[0], p[1]] for p in pts]
        a0 = math.atan2(pts[0][1] - cy, pts[0][0] - cx)
        positive = sum(turns) > 0
        delta = math.pi * 2.0 if positive else -math.pi * 2.0
        n_new = arc_segment_count(r, delta, chord_tol)
        new_pts: list[list[float]] = []
        for k in range(n_new):
            th = a0 + delta * (k / n_new)
            q = (cx + r * math.cos(th), cy + r * math.sin(th))
            if not _inside(q, bounds):
                return [[p[0], p[1]] for p in pts]
            new_pts.append([q[0], q[1]])
        return new_pts

    if not any(smooth):
        return [[p[0], p[1]] for p in pts]

    # 选一个『非弧顶点 + 下一个是弧顶点』作为起点（没有则任取非弧顶点），绕一圈扫描
    candidates = [i for i in range(n) if not smooth[i] and smooth[(i + 1) % n]]
    if candidates:
        start = candidates[0]
    else:
        start = next(i for i, s in enumerate(smooth) if not s)
    seq = [pts[(start + k) % n] for k in range(n)]
    sm = [smooth[(start + k) % n] for k in range(n)]
    seq_turns = [turns[(start + k) % n] for k in range(n)]

    # 收集替换段：key=段起始下标 -> (结束下标, 新点列)
    replacements: dict[int, tuple[int, list[tuple[float, float]]]] = {}
    k = 0
    while k < n:
        if not sm[k]:
            k += 1
            continue
        j = k
        while j + 1 < n and sm[j + 1]:
            j += 1
        positive = sum(seq_turns[t] for t in range(k + 1, j)) > 0
        res = _resample_arc_run(seq, k, j, positive, chord_tol)
        if res is None:
            k = j + 1
            continue
        rep, cx, cy, r = res
        # 与弧段相邻的尖角端点若落在拟合圆上 → 补桥接圆弧点（消除弧-边界最后一弦的弦高）
        pre: list[tuple[float, float]] = []
        post: list[tuple[float, float]] = []
        if k > 0 and not sm[k - 1] and abs(math.hypot(seq[k - 1][0] - cx, seq[k - 1][1] - cy) - r) <= _FIT_MAX_RESID_MM:
            b = _arc_bridge(cx, cy, r, seq[k - 1], seq[k], positive, chord_tol)
            if b is None:
                pre = []
            else:
                pre = b
        if j + 1 < n and not sm[j + 1] and abs(math.hypot(seq[j + 1][0] - cx, seq[j + 1][1] - cy) - r) <= _FIT_MAX_RESID_MM:
            b = _arc_bridge(cx, cy, r, seq[j], seq[j + 1], positive, chord_tol)
            if b is None:
                post = []
            else:
                post = b
        newp = pre + rep + post
        if not all(_inside(q, bounds) for q in newp):
            newp = rep  # 桥接点越界 → 退回仅替换弧段本身
            if not all(_inside(q, bounds) for q in newp):
                k = j + 1
                continue
        replacements[k] = (j, newp)
        k = j + 1

    out: list[list[float]] = []
    i = 0
    while i < n:
        if i in replacements:
            j, newp = replacements[i]
            out.extend([q[0], q[1]] for q in newp)
            i = j + 1
        else:
            out.append([seq[i][0], seq[i][1]])
            i += 1
    return out
