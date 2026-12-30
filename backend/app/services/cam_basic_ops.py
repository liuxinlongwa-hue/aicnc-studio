"""从 cam_engine.py 拆出的单工序刀路生成子模块（无状态纯函数，便于维护与单测）。"""
from __future__ import annotations

import math
from typing import Any, Callable, Optional

try:
    from shapely.geometry import LineString as ShapelyLineString
    from shapely.geometry import Point as ShapelyPoint
    from shapely.geometry import Polygon as ShapelyPolygon
    from shapely.geometry.polygon import orient as shapely_orient

    HAS_SHAPELY = True
except Exception:
    HAS_SHAPELY = False

from app.models.schemas import FeatureItem, OperationPlan, PartModel, ToolpathSegment
from app.services.arc_sampling import arc_segment_count, round_quad_segs
from app.services.engraving import generate_text_engrave_strokes
from app.services.surface_toolpath import (
    _depth_layer_zs,
    _apply_drop_cutter_offset,
    _has_surface_mesh,
    _marching_squares_contours,
    _surface_heightfield,
)


def build_basic_op_toolpath(
    *,
    op: OperationPlan,
    feature: FeatureItem,
    part: PartModel,
    ox: float,
    oy: float,
    safe_z: float,
    z_top: float,
    z_bottom: float,
    d: float,
    r: float,
    ap: float,
    ae: float,
    fx: float,
    fy: float,
    ccw_inner: bool,
    comp_dir_code: str,
    feed_rough: int,
    feed_ramp: int,
    feed_lead_in: int,
    feed_finish: int,
    feed_spring: int,
    feed_corner: int,
    start_xy: tuple[float, float],
    use_arcs: bool,
    segs: list[ToolpathSegment],
    add_seg: Callable[..., Any],
    emit_full_circle: Callable[..., Any],
    _skip_outline_points: Callable[[FeatureItem], list[tuple[float, float]]],
) -> Optional[list[ToolpathSegment]]:
    """处理 surface_* / face_mill / peck_drill / helical_bore / slot_trochoidal；未命中返回 None。"""
    if op.op_type == "surface_finish":
        # 3D 自由曲面精加工（Beta）：对导入 STL/STEP 网格的顶面高度场做平行行切。
        # 仅支持单值顶面（不允许倒扣）；球头刀尖贴面近似，适合 3D 打印件/自由曲面精修。
        if not _has_surface_mesh(part):
            return segs
        step = max(0.25, min(0.8, op.step_over, max(0.25, d * 0.35)))
        hf = _surface_heightfield(part, step)
        if hf is None:
            return segs
        xs, ys, h = hf
        _is_ball = "ball" in (op.tool_name or "").lower() or "球" in (op.tool_name or "")
        h = _apply_drop_cutter_offset(xs, ys, h, d / 2.0, corner_radius=float(getattr(op, "corner_radius", 0.0) or 0.0), is_ball_nose=_is_ball)
        xs = xs - ox
        ys = ys - oy
        prev = (start_xy[0], start_xy[1], safe_z)
        for j in range(len(ys)):
            row = h[j]
            good = row > -1e8
            i = 0
            while i < len(xs):
                if not good[i]:
                    i += 1
                    continue
                i0 = i
                while i < len(xs) and good[i]:
                    i += 1
                i1 = i - 1
                if i1 - i0 < 1:
                    continue
                rng = range(i0, i1 + 1) if j % 2 == 0 else range(i1, i0 - 1, -1)
                p0 = (float(xs[rng[0]]), float(ys[j]), float(row[rng[0]]))
                add_seg("rapid", (prev[0], prev[1], safe_z), (p0[0], p0[1], safe_z))
                add_seg("plunge", (p0[0], p0[1], safe_z), p0, feed=op.feed_z, pass_role="lead_in")
                prev = p0
                for k in rng[1:]:
                    cur = (float(xs[k]), float(ys[j]), float(row[k]))
                    add_seg("cut", prev, cur, feed=op.feed_xy, pass_role="finish")
                    prev = cur
                add_seg("rapid", prev, (prev[0], prev[1], safe_z))
                prev = (prev[0], prev[1], safe_z)
        return segs

    if op.op_type == "surface_waterline":
        # 3D 等高（水线）精加工：沿高度场每个层高的等高轮廓走刀，适合陡壁/侧壁光顺。
        if not _has_surface_mesh(part):
            return segs
        import numpy as np
        step = max(0.25, min(0.8, op.step_over if op.step_over > 0 else d * 0.35))
        hf = _surface_heightfield(part, step)
        if hf is None:
            return segs
        xs, ys, h = hf
        _is_ball = "ball" in (op.tool_name or "").lower() or "球" in (op.tool_name or "")
        h = _apply_drop_cutter_offset(xs, ys, h, d / 2.0, corner_radius=float(getattr(op, "corner_radius", 0.0) or 0.0), is_ball_nose=_is_ball)
        xs = xs - ox
        ys = ys - oy
        valid = h > -1e8
        if not valid.any():
            return segs
        zmin = float(h[valid].min())
        zmax = float(h[valid].max())
        if zmax - zmin < 1e-4:
            return segs
        level_step = max(0.15, float(op.step_down or 0.5))
        nlevels = int(np.ceil((zmax - zmin) / level_step))
        if nlevels > 240:
            level_step = (zmax - zmin) / 240.0
            nlevels = 240
        prev = (start_xy[0], start_xy[1], safe_z)
        for k in range(1, nlevels + 1):
            z = zmax - level_step * k
            if z < zmin + 0.01:
                break
            polylines = _marching_squares_contours(xs, ys, h, z)
            for chain in polylines:
                if len(chain) < 2:
                    continue
                x0, y0 = chain[0]
                add_seg("rapid", (prev[0], prev[1], safe_z), (x0, y0, safe_z))
                add_seg("plunge", (x0, y0, safe_z), (x0, y0, z), feed=op.feed_z, pass_role="lead_in")
                for a, b in zip(chain, chain[1:]):
                    add_seg("cut", (a[0], a[1], z), (b[0], b[1], z), feed=feed_finish, pass_role="finish")
                add_seg("rapid", (chain[-1][0], chain[-1][1], z), (chain[-1][0], chain[-1][1], safe_z))
                prev = (chain[-1][0], chain[-1][1], safe_z)
        return segs

    if op.op_type == "surface_rough":
        # 3D 曲面等高开粗：按层高把毛坯上高于目标曲面的材料用平行行切扫掉，留精修余量。
        if not _has_surface_mesh(part):
            return segs
        step = max(0.4, min(1.5, op.step_over if op.step_over > 0 else d * 0.45))
        hf = _surface_heightfield(part, step)
        if hf is None:
            return segs
        xs, ys, h = hf
        _is_ball = "ball" in (op.tool_name or "").lower() or "球" in (op.tool_name or "")
        h = _apply_drop_cutter_offset(xs, ys, h, d / 2.0, corner_radius=float(getattr(op, "corner_radius", 0.0) or 0.0), is_ball_nose=_is_ball)
        xs = xs - ox
        ys = ys - oy
        valid = h > -1e8
        if not valid.any():
            return segs
        zmin = float(h[valid].min())
        zmax = float(h[valid].max())
        allow = max(0.0, float(feature.floor_finish_allowance or 0.0), float(feature.wall_finish_allowance or 0.0))
        top = zmax + float(part.stock_top_allowance or 0.0)
        ap = max(0.2, float(op.step_down or 0.5))
        levels = []
        z = top - ap
        while z > zmin + allow + 0.05:
            levels.append(z)
            z -= ap
        if not levels:
            return segs
        prev = (start_xy[0], start_xy[1], safe_z)
        for z in levels:
            for j in range(len(ys)):
                row = h[j]
                good = valid[j] & (row < z - allow)
                i = 0
                while i < len(xs):
                    if not good[i]:
                        i += 1
                        continue
                    i0 = i
                    while i < len(xs) and good[i]:
                        i += 1
                    i1 = i - 1
                    if i1 - i0 < 1:
                        continue
                    rng = range(i0, i1 + 1) if j % 2 == 0 else range(i1, i0 - 1, -1)
                    p0 = (float(xs[rng[0]]), float(ys[j]), z)
                    add_seg("rapid", (prev[0], prev[1], safe_z), (p0[0], p0[1], safe_z))
                    add_seg("plunge", (p0[0], p0[1], safe_z), p0, feed=op.feed_z, pass_role="lead_in")
                    prev = p0
                    for kk in rng[1:]:
                        cur = (float(xs[kk]), float(ys[j]), z)
                        add_seg("cut", prev, cur, feed=op.feed_xy, pass_role="rough")
                        prev = cur
                    add_seg("rapid", prev, (prev[0], prev[1], safe_z))
                    prev = (prev[0], prev[1], safe_z)
        return segs

    if op.op_type == "face_mill":
        # 工业级飞面工艺（绝不直接扎进金属！）：
        # 1. 在毛坯边缘之外 r + 6mm 的纯空气区快降到 R 平面 (z_top + 2mm)，再在空气中下 Z；
        # 2. 低速平稳从侧面切入毛坯，全速走完后彻底脱出毛坯外侧 r + 5mm；
        # 3. 换行时在毛坯外侧以原生 G03/G02 180° 平滑 U 形圆弧过渡（无直角急停刀痕）；
        # 4. 自动分层 + 末层 0.15~0.20mm 薄精修光面（镜面顶面）。
        stock_x_min = -ox - (part.stock_x - part.length_x) / 2.0
        stock_x_max = part.length_x - ox + (part.stock_x - part.length_x) / 2.0
        stock_y_min = -oy - (part.stock_y - part.width_y) / 2.0
        stock_y_max = part.width_y - oy + (part.stock_y - part.width_y) / 2.0

        # 整把刀盘外缘完全退出毛坯边界之外（左 6mm / 右 5mm 纯空气区）
        x_left = stock_x_min - r - 6.0
        x_right = stock_x_max + r + 5.0
        # 左侧平稳咬入点（刚接触毛坯边缘前 1mm）
        x_bite_l = stock_x_min - r + 1.5
        x_bite_r = stock_x_max + r - 1.5

        # 合理排布 Y 行距（至少覆盖整个毛坯宽度，并避免末行极薄残边）
        y_first = stock_y_min + min(r * 0.45, ae * 0.45)
        y_last = stock_y_max - min(r * 0.45, ae * 0.45)
        if y_last <= y_first + 0.5:
            y_rows = [(stock_y_min + stock_y_max) / 2.0]
        else:
            n_rows = max(2, int(math.ceil((y_last - y_first) / ae)) + 1)
            y_rows = [y_first + (y_last - y_first) * (i / (n_rows - 1)) for i in range(n_rows)]

        # 分层 Z 深度规划：保守多刀分层 + 末层独立薄精修光刀 (0.15~0.20mm)
        total_al = max(0.05, z_top - z_bottom)
        z_levels: list[tuple[float, bool]] = []  # (z_val, is_finish_skim)
        skim = min(0.18, ap * 0.45) if total_al > 0.32 else 0.0
        if skim >= 0.08 and total_al > skim + 0.05:
            rough_span = total_al - skim
            rough_layers = max(1, int(math.ceil(rough_span / ap)))
            for li in range(1, rough_layers + 1):
                z_levels.append((round(z_top - rough_span * (li / rough_layers), 3), False))
            z_levels.append((round(z_bottom, 3), True))
        else:
            layers = max(1, int(math.ceil(total_al / ap)))
            for li in range(1, layers + 1):
                z_val = round(max(z_bottom, z_top - total_al * (li / layers)), 3)
                z_levels.append((z_val, li == layers))

        cur = (start_xy[0], start_xy[1], safe_z)
        r_plane = round(z_top + 2.0, 3)

        # 凸台避让：顶面飞面遇到凸台（岛）必须断开、抬刀跨过，不能直接从凸台顶扫过去把它整平
        boss_obstacles: list[tuple[str, float, float, float, float, float]] = []
        # 压板/虎钳禁区避让：飞面高度低于压板顶面时同样自动断开、抬高越过，防止铣进压板！
        for _fz in (part.fixtures or []):
            if _fz.z_max > z_bottom - 0.1:
                _fx_min = float(_fz.x_min) - ox
                _fx_max = float(_fz.x_max) - ox
                _fy_min = float(_fz.y_min) - oy
                _fy_max = float(_fz.y_max) - oy
                _f_rx = max(0.5, (_fx_max - _fx_min) / 2.0)
                _f_ry = max(0.5, (_fy_max - _fy_min) / 2.0)
                boss_obstacles.append((
                    "rect",
                    (_fx_min + _fx_max) / 2.0,
                    (_fy_min + _fy_max) / 2.0,
                    _f_rx,
                    _f_ry,
                    float(_fz.z_max) + 1.0,
                ))
        # 多边形凸台障碍要用真实 polygon 外扩刀半径（不是 bbox）：用 bbox 会围出大块三角残料
        boss_poly_obstacles: list[tuple[object, float]] = []
        for bf in part.features:
            if not bf.enabled or bf.type != "boss" or (bf.depth or 0.0) <= 0.1:
                continue
            if bf.sketch_plane_is_side:
                continue  # 侧面凸台不在顶面；不能投影成顶面障碍留下矩形岛（会在顶面看到白块）
            if bf.boss_shape == "circle" and (bf.diameter or bf.width or bf.length):
                boss_obstacles.append(("circle", float(bf.x) - ox, float(bf.y) - oy, float(bf.diameter or bf.width or bf.length) / 2.0, 0.0, float(bf.depth or 0.0)))
            elif bf.polygon_points and len(bf.polygon_points) >= 3:
                _poly_done = False
                if HAS_SHAPELY:
                    try:
                        _ob_pts = [(float(p[0]) - ox, float(p[1]) - oy) for p in _skip_outline_points(bf)]
                        _ob_pg = ShapelyPolygon(_ob_pts)
                        if not _ob_pg.is_valid:
                            _ob_pg = _ob_pg.buffer(0)
                        _ob_pg = _ob_pg.buffer(r, join_style="round", quad_segs=round_quad_segs(r))
                        boss_poly_obstacles.append((_ob_pg, float(bf.depth or 0.0)))
                        _poly_done = True
                    except Exception:
                        _poly_done = False
                if not _poly_done:
                    _xs = [float(p[0]) - ox for p in bf.polygon_points]
                    _ys = [float(p[1]) - oy for p in bf.polygon_points]
                    boss_obstacles.append(("rect", (min(_xs) + max(_xs)) / 2.0, (min(_ys) + max(_ys)) / 2.0, (max(_xs) - min(_xs)) / 2.0, (max(_ys) - min(_ys)) / 2.0, float(bf.depth or 0.0)))
            elif bf.length and bf.width:
                boss_obstacles.append(("rect", float(bf.x) - ox, float(bf.y) - oy, float(bf.length) / 2.0, float(bf.width) / 2.0, float(bf.depth or 0.0)))

        if boss_obstacles or boss_poly_obstacles:
            cur_xy = (start_xy[0], start_xy[1], safe_z)
            for z_val, is_fin_layer in z_levels:
                l_feed = feed_finish if is_fin_layer else feed_rough
                l_role = "finish" if is_fin_layer else "rough"
                for ri, y in enumerate(y_rows):
                    row_blocks: list[tuple[float, float]] = []
                    for _kind, _bx, _by, _rx, _ry, _bh in boss_obstacles:
                        if z_val >= _bh - 0.01:
                            continue  # 这个 z 比凸台顶还高/相等：可以整面飞过，不会切到凸台
                        if _kind == "circle":
                            reach = _rx + r + 0.02
                            _dy = y - _by
                            if abs(_dy) < reach:
                                _half = math.sqrt(max(0.0, reach * reach - _dy * _dy))
                                row_blocks.append((_bx - _half, _bx + _half))
                        elif abs(y - _by) < _ry + r + 0.02:
                            row_blocks.append((_bx - _rx - r - 0.02, _bx + _rx + r + 0.02))
                    for _pg_obs, _bh in boss_poly_obstacles:
                        if z_val >= _bh - 0.01:
                            continue
                        try:
                            _hit = _pg_obs.intersection(ShapelyLineString([(x_left, y), (x_right, y)]))
                            if _hit.is_empty:
                                continue
                            _hit_parts = list(_hit.geoms) if hasattr(_hit, "geoms") else [_hit]
                            for _hg in _hit_parts:
                                if _hg.is_empty:
                                    continue
                                _hb = _hg.bounds
                                if _hb[2] > _hb[0]:
                                    row_blocks.append((_hb[0], _hb[2]))
                        except Exception:
                            continue
                    row_blocks.sort()
                    merged: list[list[float]] = []
                    for a, b in row_blocks:
                        a = max(a, x_left)
                        b = min(b, x_right)
                        if b <= a:
                            continue
                        if merged and a <= merged[-1][1]:
                            merged[-1][1] = max(merged[-1][1], b)
                        else:
                            merged.append([a, b])
                    spans: list[tuple[float, float]] = []
                    cursor = x_left
                    for a, b in merged:
                        if a > cursor + 0.01:
                            spans.append((cursor, a))
                        cursor = max(cursor, b)
                    if cursor < x_right - 0.01:
                        spans.append((cursor, x_right))
                    if ri % 2 == 1:
                        spans = [(b, a) for a, b in reversed(spans)]
                    for a, b in spans:
                        if abs(cur_xy[2] - safe_z) > 0.05:
                            add_seg("rapid", cur_xy, (cur_xy[0], cur_xy[1], safe_z))
                            cur_xy = (cur_xy[0], cur_xy[1], safe_z)
                        if math.hypot(cur_xy[0] - a, cur_xy[1] - y) > 0.05:
                            add_seg("rapid", cur_xy, (a, y, safe_z))
                            cur_xy = (a, y, safe_z)
                        add_seg("rapid", cur_xy, (a, y, r_plane))
                        add_seg("plunge", (a, y, r_plane), (a, y, z_val), feed=op.feed_z, pass_role="lead_in")
                        add_seg("cut", (a, y, z_val), (b, y, z_val), feed=l_feed, pass_role=l_role)
                        cur_xy = (b, y, z_val)
                if abs(cur_xy[2] - safe_z) > 0.05:
                    add_seg("rapid", cur_xy, (cur_xy[0], cur_xy[1], safe_z))
                    cur_xy = (cur_xy[0], cur_xy[1], safe_z)
            return segs

        for z_val, is_fin_layer in z_levels:
            l_feed = feed_finish if is_fin_layer else feed_rough
            l_role = "finish" if is_fin_layer else "rough"
            y0 = y_rows[0]
            # 1. 安全高度快移至毛坯左侧纯空气进刀点上方 -> 快降 R 平面 -> 空气中慢速下 Z（绝不扎钢！）
            add_seg("rapid", cur, (x_left, y0, safe_z))
            add_seg("rapid", (x_left, y0, safe_z), (x_left, y0, r_plane))
            add_seg("plunge", (x_left, y0, r_plane), (x_left, y0, z_val), feed=op.feed_z, pass_role="lead_in")
            cur = (x_left, y0, z_val)

            direction = 1
            for r_idx, y in enumerate(y_rows):
                if direction == 1:
                    # 左侧平稳切入毛坯侧缘（lead_in 降速抗初次冲击）-> 全宽飞面至右侧空气区
                    if x_bite_l > cur[0] + 0.5 and x_bite_l < x_right - 1.0:
                        add_seg("cut", cur, (x_bite_l, y, z_val), feed=feed_lead_in, pass_role="lead_in")
                        cur = (x_bite_l, y, z_val)
                    add_seg("cut", cur, (x_right, y, z_val), feed=l_feed, pass_role=l_role)
                    cur = (x_right, y, z_val)
                else:
                    if x_bite_r < cur[0] - 0.5 and x_bite_r > x_left + 1.0:
                        add_seg("cut", cur, (x_bite_r, y, z_val), feed=feed_lead_in, pass_role="lead_in")
                        cur = (x_bite_r, y, z_val)
                    add_seg("cut", cur, (x_left, y, z_val), feed=l_feed, pass_role=l_role)
                    cur = (x_left, y, z_val)

                # 换行：在毛坯外部纯空气中走原生 180° 平滑 U 形圆弧（G03 右侧 / G02 左侧）
                if r_idx + 1 < len(y_rows):
                    y_next = y_rows[r_idx + 1]
                    u_r = (y_next - y) / 2.0
                    if use_arcs and u_r >= 0.5:
                        arc_k = "arc_ccw" if direction == 1 else "arc_cw"
                        add_seg(arc_k, cur, (cur[0], y_next, z_val), i_off=0.0, j_off=u_r, feed=feed_lead_in, pass_role="lead_in")
                    else:
                        add_seg("cut", cur, (cur[0], y_next, z_val), feed=feed_lead_in, pass_role="lead_in")
                    cur = (cur[0], y_next, z_val)
                direction *= -1

            # 本层结束后在毛坯外部纯空气区抬至安全高度
            add_seg("rapid", cur, (cur[0], cur[1], safe_z))
            cur = (cur[0], cur[1], safe_z)
        return segs

    if op.op_type == "peck_drill":
        mode = op.drill_mode or "full"
        q = op.peck_q if op.peck_q > 0 else max(1.5, min(3.5, d * 0.35))
        if math.hypot(fx - start_xy[0], fy - start_xy[1]) > 0.1:
            add_seg("rapid", (start_xy[0], start_xy[1], safe_z), (fx, fy, safe_z))
        add_seg("rapid", (fx, fy, safe_z), (fx, fy, 3.0))
        if mode == "straight":
            add_seg("plunge", (fx, fy, 3.0), (fx, fy, z_bottom))
            add_seg("rapid", (fx, fy, z_bottom), (fx, fy, safe_z))
            return segs
        z_cur = 0.0
        first = True
        while z_cur > z_bottom + 0.01:
            z_next = max(z_bottom, z_cur - q)
            if first:
                start_z = 3.0
            elif mode == "full":
                add_seg("rapid", (fx, fy, 3.0), (fx, fy, z_cur + 0.5))
                start_z = z_cur + 0.5
            else:
                start_z = z_cur + 0.8
            add_seg("plunge", (fx, fy, start_z), (fx, fy, z_next))
            first = False
            if z_next > z_bottom + 0.01:
                add_seg("rapid", (fx, fy, z_next), (fx, fy, 3.0 if mode == "full" else z_next + 0.8))
            z_cur = z_next
        add_seg("rapid", (fx, fy, z_cur), (fx, fy, safe_z))
        return segs

    if op.op_type == "helical_bore":
        hole_d = feature.diameter or 12.0
        max_r = max(0.3, (hole_d - d) / 2.0)
        pitch = max(0.01, ap)
        total_depth = abs(z_bottom)
        # 紧贴材料顶面 +0.3mm 起旋（不再从 Z+2.0mm 高空慢转 5~6 圈空气！）
        has_top_face_op = any(f.enabled and f.type == "top_face" and f.depth > 0.05 for f in part.features)
        mat_top_z = 0.0 if (has_top_face_op or part.stock_top_allowance <= 0.05) else part.stock_top_allowance
        ramp_start_z = round(mat_top_z + 0.3, 3)
        rapid_approach_z = round(max(2.0, ramp_start_z + 1.5), 3)

        if math.hypot(fx - start_xy[0], fy - start_xy[1]) > 0.1:
            add_seg("rapid", (start_xy[0], start_xy[1], safe_z), (fx, fy, safe_z))
        add_seg("rapid", (fx, fy, safe_z), (fx, fy, rapid_approach_z))
        add_seg("plunge", (fx, fy, rapid_approach_z), (fx, fy, ramp_start_z), feed=op.feed_z)

        # 大孔防中心残料孤岛：当孔径 > 1.85 × 刀具直径（例如 Ø30 大孔配 Ø10 立铣刀）时，
        # 自动采用【分层中心螺旋下刀 + 同心圆由内向外逐圈扩铣】，彻底清空孔心圆柱残料！
        if hole_d > d * 1.85:
            _zs = _depth_layer_zs(z_bottom, ap)   # 统一 Z 分层：最后一层一定 = z_bottom
            layers = len(_zs)
            inner_r = min(max_r, max(0.4, d * 0.38))
            radial_step = max(0.05, min(ae, d * 0.55))
            radii: list[float] = []
            cur_r = inner_r
            while cur_r < max_r - 0.05:
                radii.append(cur_r)
                cur_r += radial_step
            radii.append(max_r)

            for li in range(1, layers + 1):
                z_prev = ramp_start_z if li == 1 else _zs[li - 2]
                z_layer = _zs[li - 1]
                # 1. 中心螺旋斜坡下刀至本层深度（自动降速至斜坡进给 feed_ramp 防轴向冲击）
                add_seg("plunge", (fx, fy, z_prev), (fx + inner_r, fy, z_prev))
                if use_arcs:
                    emit_full_circle(fx, fy, inner_r, z_prev, z_layer, ccw=ccw_inner, feed=feed_ramp, pass_role="ramp")
                    emit_full_circle(fx, fy, inner_r, z_layer, z_layer, ccw=ccw_inner, feed=feed_rough, pass_role="rough")
                else:
                    steps = 48
                    dir_sign = 1.0 if ccw_inner else -1.0
                    prev = (fx + inner_r, fy, z_prev)
                    for s in range(1, steps + 1):
                        t = s / steps
                        ang = dir_sign * 2.0 * math.pi * t
                        nxt = (fx + inner_r * math.cos(ang), fy + inner_r * math.sin(ang), z_prev + (z_layer - z_prev) * t)
                        add_seg("helix", prev, nxt, feed=feed_ramp, pass_role="ramp")
                        prev = nxt
                # 2. 同心圆逐圈向外扩铣清空全底面（最外一圈以精修进给光孔壁）
                prev_r = inner_r
                for r_idx, rr in enumerate(radii[1:], start=1):
                    is_outer_fin = (r_idx == len(radii) - 1) and (li == layers)
                    r_feed = feed_finish if is_outer_fin else feed_rough
                    r_role = "finish" if is_outer_fin else "rough"
                    add_seg("cut", (fx + prev_r, fy, z_layer), (fx + rr, fy, z_layer), feed=feed_lead_in, pass_role="lead_in")
                    if use_arcs:
                        emit_full_circle(fx, fy, rr, z_layer, z_layer, ccw=ccw_inner, feed=r_feed, pass_role=r_role)
                    else:
                        steps = 48
                        dir_sign = 1.0 if ccw_inner else -1.0
                        prev = (fx + rr, fy, z_layer)
                        for s in range(1, steps + 1):
                            ang = dir_sign * 2.0 * math.pi * (s / steps)
                            nxt = (fx + rr * math.cos(ang), fy + rr * math.sin(ang), z_layer)
                            add_seg("cut", prev, nxt, feed=r_feed, pass_role=r_role)
                            prev = nxt
                    prev_r = rr
                # 3. 退回孔心准备下一层或抬刀（避免划伤已精修孔壁）
                add_seg("cut", (fx + prev_r, fy, z_layer), (fx, fy, z_layer), feed=feed_lead_in, pass_role="lead_in")
            add_seg("rapid", (fx, fy, z_bottom), (fx, fy, safe_z))
            return segs

        # 常规单环螺旋镗孔（hole_d <= 1.85 * d，刀刃可完全覆盖孔心无残料）
        helix_span = ramp_start_z + total_depth
        turns = max(1, int(math.ceil(helix_span / pitch)))
        add_seg("plunge", (fx, fy, ramp_start_z), (fx + max_r, fy, ramp_start_z))

        if use_arcs:
            z_cur = ramp_start_z
            for ti in range(1, turns + 1):
                z_next = max(z_bottom, ramp_start_z - helix_span * (ti / turns))
                emit_full_circle(fx, fy, max_r, z_cur, z_next, ccw=ccw_inner, feed=feed_ramp, pass_role="ramp")
                z_cur = z_next
            # 孔底整圆精修消除螺旋底痕（切换精修进给 feed_finish）
            emit_full_circle(fx, fy, max_r, z_bottom, z_bottom, ccw=ccw_inner, feed=feed_finish, pass_role="finish")
            # 脱离孔壁回到孔心，防止抬刀留下竖直划痕
            add_seg("cut", (fx + max_r, fy, z_bottom), (fx, fy, z_bottom), feed=feed_lead_in, pass_role="lead_in")
        else:
            steps_per_turn = 48
            total_steps = turns * steps_per_turn
            dir_sign = 1.0 if ccw_inner else -1.0
            prev = (fx + max_r, fy, ramp_start_z)
            for i in range(1, total_steps + 1):
                t = i / total_steps
                angle = dir_sign * 2.0 * math.pi * turns * t
                z = max(z_bottom, ramp_start_z - helix_span * t)
                nxt = (fx + max_r * math.cos(angle), fy + max_r * math.sin(angle), z)
                add_seg("helix", prev, nxt, feed=feed_ramp, pass_role="ramp")
                prev = nxt
            add_seg("cut", prev, (fx, fy, z_bottom), feed=feed_lead_in, pass_role="lead_in")

        add_seg("rapid", (fx, fy, z_bottom), (fx, fy, safe_z))
        return segs

    if op.op_type == "slot_trochoidal":
        slot_len = max(d + 2.0, feature.length or 36.0)
        slot_w = max(d + 0.6, feature.width or 7.0)
        wall_al = feature.wall_finish_allowance if op.anti_witness_mark else 0.0
        troch_r = max(0.35, (slot_w - d) / 2.0 - wall_al)
        x_start = fx - (slot_len - d) / 2.0 + troch_r
        x_end = fx + (slot_len - d) / 2.0 - troch_r
        layers = max(1, math.ceil(abs(z_bottom) / ap))
        step_advance = max(0.05, min(ae, 1.2))
        loops = max(3, int(math.ceil(max(1.0, x_end - x_start) / step_advance)))

        add_seg("rapid", (x_start, fy, safe_z), (x_start, fy, 2.0))
        for li in range(1, layers + 1):
            z = max(z_bottom, -li * ap)
            z_prev = 2.0 if li == 1 else max(z_bottom, -(li - 1) * ap)
            add_seg("plunge", (x_start, fy, z_prev), (x_start + troch_r, fy, z_prev))
            if use_arcs:
                # 起点原生螺旋下刀 + 原生半圆弧摆线前进（将 28,000 行直线压缩至 ~2,500 行原生 G03/G02！）
                emit_full_circle(x_start, fy, troch_r, z_prev, z, ccw=ccw_inner, feed=feed_ramp, pass_role="ramp")
                prev_cx = x_start
                for lp in range(1, loops + 1):
                    cx = x_start + (x_end - x_start) * (lp / loops)
                    add_seg("cut", (prev_cx + troch_r, fy, z), (cx + troch_r, fy, z), feed=feed_rough, pass_role="rough")
                    emit_full_circle(cx, fy, troch_r, z, z, ccw=ccw_inner, feed=feed_rough, pass_role="rough")
                    prev_cx = cx
                add_seg("rapid", (prev_cx + troch_r, fy, z), (prev_cx + troch_r, fy, safe_z))
            else:
                prev = (x_start + troch_r, fy, z)
                for lp in range(loops + 1):
                    cx = x_start + (x_end - x_start) * (lp / max(1, loops))
                    for s in range(1, 11):
                        ang = (2.0 * math.pi * (s / 10.0)) * (1.0 if ccw_inner else -1.0)
                        nxt = (cx + troch_r * math.cos(ang), fy + troch_r * math.sin(ang), z)
                        add_seg("cut", prev, nxt, feed=feed_rough, pass_role="rough")
                        prev = nxt
                add_seg("rapid", prev, (prev[0], prev[1], safe_z))

        # 槽侧壁全刃顺/逆铣精修 + 切向重叠 + 独立精修进给 + 可选 G41/G42 刀补 + 弹簧光刀
        if op.anti_witness_mark:
            fin_half_w = max(0.2, (slot_w - d) / 2.0)
            fin_half_l = max(0.5, (slot_len - d) / 2.0)
            # 槽端圆角必须按设计 corner_radius 走真实圆弧（腰形槽 corner_radius=槽宽/2 → 全圆端）：
            # 旧版精修环是纯矩形 → 实际只切出「圆角=刀半径」的方头槽，与设计轮廓 / 仿真 liner 错位，
            # 槽端留残料或过切、liner 与切削面之间露锯齿。r_path = 设计圆角半径 − 刀半径 = 刀心圆弧半径。
            r_path = max(0.0, min(fin_half_w, fin_half_l, float(feature.corner_radius or 0.0) - r))
            use_round = bool(use_arcs and r_path >= 0.25)
            use_poly_round = bool((not use_arcs) and r_path >= 0.25)
            passes = 2 if op.spring_pass else 1
            comp_on = comp_dir_code if op.use_cutter_comp else None
            comp_off = "G40" if op.use_cutter_comp else None
            for pass_i in range(passes):
                p_feed = feed_spring if pass_i == 1 else feed_finish
                p_corner_feed = feed_spring if pass_i == 1 else feed_corner
                p_role = "spring" if pass_i == 1 else "finish"
                add_seg("rapid", (fx, fy, safe_z), (fx, fy, 2.0))
                add_seg("plunge", (fx, fy, 2.0), (fx, fy, z_bottom))
                add_seg("cut", (fx, fy, z_bottom), (fx, fy - fin_half_w, z_bottom), comp=comp_on, feed=feed_lead_in, pass_role="lead_in")
                prev = (fx, fy - fin_half_w, z_bottom)
                if use_poly_round:
                    # 控制器禁用 G02/G03（use_arcs=False）时，仍按弦高自适应离散圆角，绝不退回直角方头槽
                    n_q = max(4, arc_segment_count(r_path, math.pi / 2.0))
                    if ccw_inner:
                        corners = [
                            (fx + fin_half_l - r_path, fy - fin_half_w + r_path, -math.pi / 2.0, math.pi / 2.0),
                            (fx + fin_half_l - r_path, fy + fin_half_w - r_path, 0.0, math.pi / 2.0),
                            (fx - fin_half_l + r_path, fy + fin_half_w - r_path, math.pi / 2.0, math.pi / 2.0),
                            (fx - fin_half_l + r_path, fy - fin_half_w + r_path, math.pi, math.pi / 2.0),
                        ]
                        ov_pt = (fx + min(2.5, max(0.3, fin_half_l - r_path) * 0.5), fy - fin_half_w, z_bottom)
                    else:
                        corners = [
                            (fx - fin_half_l + r_path, fy - fin_half_w + r_path, -math.pi / 2.0, -math.pi / 2.0),
                            (fx - fin_half_l + r_path, fy + fin_half_w - r_path, -math.pi, -math.pi / 2.0),
                            (fx + fin_half_l - r_path, fy + fin_half_w - r_path, -math.pi * 1.5, -math.pi / 2.0),
                            (fx + fin_half_l - r_path, fy - fin_half_w + r_path, -math.pi * 2.0, -math.pi / 2.0),
                        ]
                        ov_pt = (fx - min(2.5, max(0.3, fin_half_l - r_path) * 0.5), fy - fin_half_w, z_bottom)
                    for ccx_r, ccy_r, a0_r, sw_r in corners:
                        c_start = (ccx_r + r_path * math.cos(a0_r), ccy_r + r_path * math.sin(a0_r), z_bottom)
                        add_seg("cut", prev, c_start, feed=p_feed, pass_role=p_role)
                        prev = c_start
                        for k in range(1, n_q + 1):
                            ang = a0_r + sw_r * (k / n_q)
                            nxt = (ccx_r + r_path * math.cos(ang), ccy_r + r_path * math.sin(ang), z_bottom)
                            add_seg("cut", prev, nxt, feed=p_corner_feed, pass_role="corner")
                            prev = nxt
                    add_seg("cut", prev, ov_pt, feed=p_feed, pass_role=p_role)
                    prev = ov_pt
                elif use_round:
                    if ccw_inner:
                        p1 = (fx + fin_half_l - r_path, fy - fin_half_w, z_bottom)
                        p2 = (fx + fin_half_l, fy - fin_half_w + r_path, z_bottom)
                        p3 = (fx + fin_half_l, fy + fin_half_w - r_path, z_bottom)
                        p4 = (fx + fin_half_l - r_path, fy + fin_half_w, z_bottom)
                        p5 = (fx - fin_half_l + r_path, fy + fin_half_w, z_bottom)
                        p6 = (fx - fin_half_l, fy + fin_half_w - r_path, z_bottom)
                        p7 = (fx - fin_half_l, fy - fin_half_w + r_path, z_bottom)
                        p8 = (fx - fin_half_l + r_path, fy - fin_half_w, z_bottom)
                        ov_pt = (fx + min(2.5, max(0.3, fin_half_l - r_path) * 0.5), fy - fin_half_w, z_bottom)
                        add_seg("cut", prev, p1, feed=p_feed, pass_role=p_role)
                        add_seg("arc_ccw", p1, p2, i_off=0.0, j_off=r_path, feed=p_corner_feed, pass_role="corner")
                        add_seg("cut", p2, p3, feed=p_feed, pass_role=p_role)
                        add_seg("arc_ccw", p3, p4, i_off=-r_path, j_off=0.0, feed=p_corner_feed, pass_role="corner")
                        add_seg("cut", p4, p5, feed=p_feed, pass_role=p_role)
                        add_seg("arc_ccw", p5, p6, i_off=0.0, j_off=-r_path, feed=p_corner_feed, pass_role="corner")
                        add_seg("cut", p6, p7, feed=p_feed, pass_role=p_role)
                        add_seg("arc_ccw", p7, p8, i_off=r_path, j_off=0.0, feed=p_corner_feed, pass_role="corner")
                        add_seg("cut", p8, ov_pt, feed=p_feed, pass_role=p_role)
                        prev = ov_pt
                    else:
                        p1 = (fx - fin_half_l + r_path, fy - fin_half_w, z_bottom)
                        p2 = (fx - fin_half_l, fy - fin_half_w + r_path, z_bottom)
                        p3 = (fx - fin_half_l, fy + fin_half_w - r_path, z_bottom)
                        p4 = (fx - fin_half_l + r_path, fy + fin_half_w, z_bottom)
                        p5 = (fx + fin_half_l - r_path, fy + fin_half_w, z_bottom)
                        p6 = (fx + fin_half_l, fy + fin_half_w - r_path, z_bottom)
                        p7 = (fx + fin_half_l, fy - fin_half_w + r_path, z_bottom)
                        p8 = (fx + fin_half_l - r_path, fy - fin_half_w, z_bottom)
                        ov_pt = (fx - min(2.5, max(0.3, fin_half_l - r_path) * 0.5), fy - fin_half_w, z_bottom)
                        add_seg("cut", prev, p1, feed=p_feed, pass_role=p_role)
                        add_seg("arc_cw", p1, p2, i_off=0.0, j_off=r_path, feed=p_corner_feed, pass_role="corner")
                        add_seg("cut", p2, p3, feed=p_feed, pass_role=p_role)
                        add_seg("arc_cw", p3, p4, i_off=r_path, j_off=0.0, feed=p_corner_feed, pass_role="corner")
                        add_seg("cut", p4, p5, feed=p_feed, pass_role=p_role)
                        add_seg("arc_cw", p5, p6, i_off=0.0, j_off=-r_path, feed=p_corner_feed, pass_role="corner")
                        add_seg("cut", p6, p7, feed=p_feed, pass_role=p_role)
                        add_seg("arc_cw", p7, p8, i_off=-r_path, j_off=0.0, feed=p_corner_feed, pass_role="corner")
                        add_seg("cut", p8, ov_pt, feed=p_feed, pass_role=p_role)
                        prev = ov_pt
                else:
                    loop_pts = (
                        [
                            (fx + fin_half_l, fy - fin_half_w, z_bottom),
                            (fx + fin_half_l, fy + fin_half_w, z_bottom),
                            (fx - fin_half_l, fy + fin_half_w, z_bottom),
                            (fx - fin_half_l, fy - fin_half_w, z_bottom),
                            (fx + 2.0, fy - fin_half_w, z_bottom),
                        ]
                        if ccw_inner
                        else [
                            (fx - fin_half_l, fy - fin_half_w, z_bottom),
                            (fx - fin_half_l, fy + fin_half_w, z_bottom),
                            (fx + fin_half_l, fy + fin_half_w, z_bottom),
                            (fx + fin_half_l, fy - fin_half_w, z_bottom),
                            (fx - 2.0, fy - fin_half_w, z_bottom),
                        ]
                    )
                    for p in loop_pts:
                        add_seg("cut", prev, p, feed=p_feed, pass_role=p_role)
                        prev = p
                add_seg("cut", prev, (fx, fy, z_bottom), comp=comp_off, feed=feed_lead_in, pass_role="lead_in")
                add_seg("rapid", (fx, fy, z_bottom), (fx, fy, safe_z))
        return segs
    return None
