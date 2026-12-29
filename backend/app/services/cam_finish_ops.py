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
    _has_surface_mesh,
    _marching_squares_contours,
    _surface_heightfield,
)


def build_finish_op_toolpath(
    *,
    op: OperationPlan,
    feature: FeatureItem,
    part: PartModel,
    ox: float,
    oy: float,
    safe_z: float,
    z_bottom: float,
    d: float,
    r: float,
    ap: float,
    ae: float,
    fx: float,
    fy: float,
    ccw_inner: bool,
    ccw_outer: bool,
    comp_dir_code: str,
    feed_rough: int,
    feed_lead_in: int,
    feed_finish: int,
    feed_spring: int,
    start_xy: tuple[float, float],
    use_arcs: bool,
    segs: list[ToolpathSegment],
    add_seg: Callable[..., Any],
    emit_full_circle: Callable[..., Any],
    _skip_outline_points: Callable[[FeatureItem], list[tuple[float, float]]],
) -> list[ToolpathSegment]:
    """处理 chamfer_mill / fillet_mill / boss_mill / engrave_* / contour_finish。"""
    if op.op_type == "chamfer_mill":
        # 90° 倒角刀 45° 侧刃避尖精准倒斜角 C（外边缘 / 圆形外边 / 孔口圆边 / 型腔内边）
        c_size = max(0.2, min(3.5, feature.chamfer or part.edge_chamfer or 0.5))
        tip_clear = 0.45  # 刀尖避空偏移，防止刀尖线速度=0崩尖
        z_ch = round(-(c_size + tip_clear), 3)
        rad_off = tip_clear  # 45° 刀刃：Z 深入 (c + tip_clear) 时，刀心偏离棱边 +tip_clear 正好切出 C 宽斜角
        if feature.diameter and feature.diameter > 2.0 and (feature.id.endswith("__ch") or "孔" in feature.name):
            # 圆形孔口倒 45° 斜角（原生整圆 G03/G02）
            ch_r = max(0.3, feature.diameter / 2.0 - rad_off)
            add_seg("rapid", (start_xy[0], start_xy[1], safe_z), (fx, fy, safe_z))
            add_seg("rapid", (fx, fy, safe_z), (fx, fy, 2.0))
            add_seg("plunge", (fx, fy, 2.0), (fx, fy, z_ch), feed=op.feed_z, pass_role="lead_in")
            add_seg("cut", (fx, fy, z_ch), (fx + ch_r, fy, z_ch), feed=feed_lead_in, pass_role="lead_in")
            emit_full_circle(fx, fy, ch_r, z_ch, z_ch, ccw=ccw_inner, feed=feed_finish, pass_role="finish")
            add_seg("cut", (fx + ch_r, fy, z_ch), (fx, fy, z_ch), feed=feed_lead_in, pass_role="lead_in")
            add_seg("rapid", (fx, fy, z_ch), (fx, fy, safe_z))
            return segs

        if part.part_shape == "circular" and not feature.id.endswith("__ch"):
            # 圆形法兰外顶边 45° 倒斜角
            ch_r = min(part.length_x, part.width_y) / 2.0 + rad_off
            cx_c = part.length_x / 2.0 - ox
            cy_c = part.width_y / 2.0 - oy
            ex_c = cx_c + ch_r + r + 3.0
            add_seg("rapid", (start_xy[0], start_xy[1], safe_z), (ex_c, cy_c, safe_z))
            add_seg("rapid", (ex_c, cy_c, safe_z), (ex_c, cy_c, 2.0))
            add_seg("plunge", (ex_c, cy_c, 2.0), (ex_c, cy_c, z_ch), feed=op.feed_z, pass_role="lead_in")
            add_seg("cut", (ex_c, cy_c, z_ch), (cx_c + ch_r, cy_c, z_ch), feed=feed_lead_in, pass_role="lead_in")
            emit_full_circle(cx_c, cy_c, ch_r, z_ch, z_ch, ccw=ccw_outer, feed=feed_finish, pass_role="finish")
            add_seg("cut", (cx_c + ch_r, cy_c, z_ch), (ex_c, cy_c, z_ch), feed=feed_lead_in, pass_role="lead_in")
            add_seg("rapid", (ex_c, cy_c, z_ch), (ex_c, cy_c, safe_z))
            return segs

        # 顶面外围（或选定单边 edge_chamfers / 型腔内口）45° 去毛刺倒斜角
        is_inner_pocket = feature.id.endswith("__ch") and feature.length and feature.width
        sign = -1.0 if is_inner_pocket else 1.0
        hw = max(1.0, (feature.length or part.length_x) / 2.0 + sign * rad_off)
        hh = max(1.0, (feature.width or part.width_y) / 2.0 + sign * rad_off)
        ec_map = {} if is_inner_pocket else (part.edge_chamfers or {})
        active_edges = [(k, v) for k, v in ec_map.items() if v > 0.15]
        if active_edges and len(active_edges) < 4:
            # 仅对用户选中的单条/多条顶面棱边精准走刀（两头空切引刀防啃角）
            over = r + 3.0
            edge_tracks: dict[str, tuple[tuple[float, float], tuple[float, float]]] = {
                "top_front": ((fx - hw - over, fy - hh), (fx + hw + over, fy - hh)),
                "top_back": ((fx + hw + over, fy + hh), (fx - hw - over, fy + hh)),
                "top_left": ((fx - hw, fy + hh + over), (fx - hw, fy - hh - over)),
                "top_right": ((fx + hw, fy - hh - over), (fx + hw, fy + hh + over)),
            }
            cur_xy = start_xy
            for ek, c_e in active_edges:
                if ek not in edge_tracks:
                    continue
                p_start, p_end = edge_tracks[ek]
                ze = round(-(max(0.2, min(3.5, float(c_e))) + tip_clear), 3)
                add_seg("rapid", (cur_xy[0], cur_xy[1], safe_z), (p_start[0], p_start[1], safe_z))
                add_seg("rapid", (p_start[0], p_start[1], safe_z), (p_start[0], p_start[1], 2.0))
                add_seg("plunge", (p_start[0], p_start[1], 2.0), (p_start[0], p_start[1], ze), feed=op.feed_z, pass_role="lead_in")
                add_seg("cut", (p_start[0], p_start[1], ze), (p_end[0], p_end[1], ze), feed=feed_finish, pass_role="finish")
                add_seg("rapid", (p_end[0], p_end[1], ze), (p_end[0], p_end[1], safe_z))
                cur_xy = p_end
            return segs

        lead_x = fx if is_inner_pocket else (fx - hw - r - 3.0)
        lead_y = fy if is_inner_pocket else (fy - hh)
        add_seg("rapid", (start_xy[0], start_xy[1], safe_z), (lead_x, lead_y, safe_z))
        add_seg("rapid", (lead_x, lead_y, safe_z), (lead_x, lead_y, 2.0))
        add_seg("plunge", (lead_x, lead_y, 2.0), (lead_x, lead_y, z_ch), feed=op.feed_z, pass_role="lead_in")
        pts_ch = (
            [
                (fx - hw, fy - hh, z_ch),
                (fx - hw, fy + hh, z_ch),
                (fx + hw, fy + hh, z_ch),
                (fx + hw, fy - hh, z_ch),
                (fx - hw, fy - hh, z_ch),
                (lead_x, lead_y, z_ch),
            ]
            if not ccw_outer
            else [
                (fx - hw, fy - hh, z_ch),
                (fx + hw, fy - hh, z_ch),
                (fx + hw, fy + hh, z_ch),
                (fx - hw, fy + hh, z_ch),
                (fx - hw, fy - hh, z_ch),
                (lead_x, lead_y, z_ch),
            ]
        )
        prev = (lead_x, lead_y, z_ch)
        for i_p, p in enumerate(pts_ch):
            add_seg("cut", prev, p, feed=feed_lead_in if i_p in (0, len(pts_ch) - 1) else feed_finish, pass_role="lead_in" if i_p in (0, len(pts_ch) - 1) else "finish")
            prev = p
        add_seg("rapid", prev, (prev[0], prev[1], safe_z))
        return segs

    if op.op_type == "fillet_mill":
        # 球头刀 3D 分层等高圆弧扫掠（在顶边 / 孔口铣出真正圆润顺滑的 R 圆弧过渡面）
        r_f = max(0.3, min(6.0, feature.top_fillet or part.top_fillet or 2.0))
        r_b = max(0.5, d / 2.0)
        n_passes = max(5, min(10, int(round(r_f * 2.5))))
        tef_map = part.top_edge_fillets or {}

        # A) 圆形孔口圆润倒圆角
        if feature.diameter and feature.diameter > 1.5 and (feature.id.endswith("__fil") or "孔" in feature.name):
            r_h = feature.diameter / 2.0
            add_seg("rapid", (start_xy[0], start_xy[1], safe_z), (fx, fy, safe_z))
            add_seg("rapid", (fx, fy, safe_z), (fx, fy, 2.0))
            prev_z = 2.0
            for k in range(1, n_passes + 1):
                theta = (k / n_passes) * (math.pi / 2.0)
                z_prog = round(-(r_f + r_b) * (1.0 - math.cos(theta)), 3)
                r_path = max(0.25, round(r_h + r_f - (r_f + r_b) * math.sin(theta), 3))
                add_seg("plunge", (fx, fy, prev_z), (fx, fy, z_prog), feed=op.feed_z, pass_role="lead_in")
                add_seg("cut", (fx, fy, z_prog), (fx + r_path, fy, z_prog), feed=feed_lead_in, pass_role="lead_in")
                emit_full_circle(fx, fy, r_path, z_prog, z_prog, ccw=ccw_inner, feed=feed_finish, pass_role="finish")
                add_seg("cut", (fx + r_path, fy, z_prog), (fx, fy, z_prog), feed=feed_lead_in, pass_role="lead_in")
                prev_z = z_prog
            add_seg("rapid", (fx, fy, prev_z), (fx, fy, safe_z))
            return segs

        # B) 圆形零件外顶边圆润倒圆角
        if part.part_shape == "circular" and not feature.id.endswith("__fil"):
            part_rad = min(part.length_x, part.width_y) / 2.0
            cx_c = part.length_x / 2.0 - ox
            cy_c = part.width_y / 2.0 - oy
            ex_c = cx_c + part_rad + r_b + 3.0
            add_seg("rapid", (start_xy[0], start_xy[1], safe_z), (ex_c, cy_c, safe_z))
            add_seg("rapid", (ex_c, cy_c, safe_z), (ex_c, cy_c, 2.0))
            prev_z = 2.0
            for k in range(1, n_passes + 1):
                theta = (k / n_passes) * (math.pi / 2.0)
                z_prog = round(-(r_f + r_b) * (1.0 - math.cos(theta)), 3)
                off_out = -r_f + (r_f + r_b) * math.sin(theta)
                r_path = round(part_rad + off_out, 3)
                add_seg("plunge", (ex_c, cy_c, prev_z), (ex_c, cy_c, z_prog), feed=op.feed_z, pass_role="lead_in")
                add_seg("cut", (ex_c, cy_c, z_prog), (cx_c + r_path, cy_c, z_prog), feed=feed_lead_in, pass_role="lead_in")
                emit_full_circle(cx_c, cy_c, r_path, z_prog, z_prog, ccw=ccw_outer, feed=feed_finish, pass_role="finish")
                add_seg("cut", (cx_c + r_path, cy_c, z_prog), (ex_c, cy_c, z_prog), feed=feed_lead_in, pass_role="lead_in")
                prev_z = z_prog
            add_seg("rapid", (ex_c, cy_c, prev_z), (ex_c, cy_c, safe_z))
            return segs

        # C) 矩形零件顶面外边（全部四边或选定 1~3 条单边）3D 球头刀分层扫掠
        is_inner_pocket = feature.id.endswith("__fil") and feature.length and feature.width
        hw_base = (feature.length or part.length_x) / 2.0
        hh_base = (feature.width or part.width_y) / 2.0
        active_edges = [] if is_inner_pocket else [(k, v) for k, v in tef_map.items() if v > 0.15]

        if active_edges and len(active_edges) < 4:
            cur_xy = start_xy
            over = r_b + 3.0
            for ek, r_edge_raw in active_edges:
                re_val = max(0.3, min(6.0, float(r_edge_raw)))
                n_ep = max(5, min(10, int(round(re_val * 2.5))))
                for k in range(1, n_ep + 1):
                    theta = (k / n_ep) * (math.pi / 2.0)
                    z_prog = round(-(re_val + r_b) * (1.0 - math.cos(theta)), 3)
                    off_out = -re_val + (re_val + r_b) * math.sin(theta)
                    if ek == "top_front":
                        p_s, p_e = (fx - hw_base - over, fy - hh_base - off_out), (fx + hw_base + over, fy - hh_base - off_out)
                    elif ek == "top_back":
                        p_s, p_e = (fx + hw_base + over, fy + hh_base + off_out), (fx - hw_base - over, fy + hh_base + off_out)
                    elif ek == "top_left":
                        p_s, p_e = (fx - hw_base - off_out, fy + hh_base + over), (fx - hw_base - off_out, fy - hh_base - over)
                    else:
                        p_s, p_e = (fx + hw_base + off_out, fy - hh_base - over), (fx + hw_base + off_out, fy + hh_base + over)
                    if k == 1:
                        add_seg("rapid", (cur_xy[0], cur_xy[1], safe_z), (p_s[0], p_s[1], safe_z))
                        add_seg("rapid", (p_s[0], p_s[1], safe_z), (p_s[0], p_s[1], 2.0))
                        add_seg("plunge", (p_s[0], p_s[1], 2.0), (p_s[0], p_s[1], z_prog), feed=op.feed_z, pass_role="lead_in")
                    else:
                        add_seg("rapid", (cur_xy[0], cur_xy[1], z_prog + 0.5), (p_s[0], p_s[1], z_prog))
                    add_seg("cut", (p_s[0], p_s[1], z_prog), (p_e[0], p_e[1], z_prog), feed=feed_finish, pass_role="finish")
                    cur_xy = p_e
                add_seg("rapid", (cur_xy[0], cur_xy[1], -(re_val + r_b)), (cur_xy[0], cur_xy[1], safe_z))
            return segs

        lead_x = fx if is_inner_pocket else (fx - hw_base - r_b - 3.5)
        lead_y = fy if is_inner_pocket else (fy - hh_base)
        add_seg("rapid", (start_xy[0], start_xy[1], safe_z), (lead_x, lead_y, safe_z))
        add_seg("rapid", (lead_x, lead_y, safe_z), (lead_x, lead_y, 2.0))
        prev_z = 2.0
        for k in range(1, n_passes + 1):
            theta = (k / n_passes) * (math.pi / 2.0)
            z_prog = round(-(r_f + r_b) * (1.0 - math.cos(theta)), 3)
            off_out = -r_f + (r_f + r_b) * math.sin(theta)
            sign = -1.0 if is_inner_pocket else 1.0
            hw = max(0.8, hw_base + sign * off_out)
            hh = max(0.8, hh_base + sign * off_out)
            add_seg("plunge", (lead_x, lead_y, prev_z), (lead_x, lead_y, z_prog), feed=op.feed_z, pass_role="lead_in")
            pts_f = (
                [
                    (fx - hw, fy - hh, z_prog),
                    (fx - hw, fy + hh, z_prog),
                    (fx + hw, fy + hh, z_prog),
                    (fx + hw, fy - hh, z_prog),
                    (fx - hw, fy - hh, z_prog),
                    (lead_x, lead_y, z_prog),
                ]
                if not ccw_outer
                else [
                    (fx - hw, fy - hh, z_prog),
                    (fx + hw, fy - hh, z_prog),
                    (fx + hw, fy + hh, z_prog),
                    (fx - hw, fy + hh, z_prog),
                    (fx - hw, fy - hh, z_prog),
                    (lead_x, lead_y, z_prog),
                ]
            )
            prev = (lead_x, lead_y, z_prog)
            for i_p, p in enumerate(pts_f):
                add_seg(
                    "cut",
                    prev,
                    p,
                    feed=feed_lead_in if i_p in (0, len(pts_f) - 1) else feed_finish,
                    pass_role="lead_in" if i_p in (0, len(pts_f) - 1) else "finish",
                )
                prev = p
            prev_z = z_prog
        add_seg("rapid", (lead_x, lead_y, prev_z), (lead_x, lead_y, safe_z))
        return segs

    if op.op_type == "boss_mill":
        # 拉伸凸台外周分层轮廓铣削（从 Z=+depth 向下分层清至 Z=0 基准顶面）
        boss_h = max(0.5, feature.depth or 4.0)
        b_layers = max(1, math.ceil(boss_h / ap))
        if feature.boss_shape == "circle" and (feature.diameter or feature.width):
            b_rad = (feature.diameter or feature.width or 20.0) / 2.0 + r
            ex_x = fx + b_rad + d * 0.8
            add_seg("rapid", (start_xy[0], start_xy[1], safe_z), (ex_x, fy, safe_z))
            add_seg("rapid", (ex_x, fy, safe_z), (ex_x, fy, boss_h + 2.0))
            for li in range(1, b_layers + 1):
                z = round(max(0.0, boss_h - li * ap), 3)
                is_fin = li == b_layers
                add_seg("plunge", (ex_x, fy, boss_h + 2.0 if li == 1 else round(max(0.0, boss_h - (li - 1) * ap), 3)), (ex_x, fy, z), feed=op.feed_z, pass_role="lead_in")
                add_seg("cut", (ex_x, fy, z), (fx + b_rad, fy, z), feed=feed_lead_in, pass_role="lead_in")
                emit_full_circle(fx, fy, b_rad, z, z, ccw=ccw_outer, feed=feed_finish if is_fin else feed_rough, pass_role="finish" if is_fin else "rough")
                add_seg("cut", (fx + b_rad, fy, z), (ex_x, fy, z), feed=feed_lead_in, pass_role="lead_in")
            add_seg("rapid", (ex_x, fy, 0.0), (ex_x, fy, safe_z))
            return segs

        # 多边形 / 带圆角矩形凸台：按真实轮廓向外偏置刀半径走，不能再拿外接矩形瞎切
        if (feature.boss_shape == "polygon" and feature.polygon_points and len(feature.polygon_points) >= 3) or (
            feature.boss_shape not in ("circle", "polygon") and (feature.corner_radius or 0.0) > 0.05 and feature.length and feature.width
        ):
            _boss_loop = _skip_outline_points(feature)
            if len(_boss_loop) >= 3 and HAS_SHAPELY:
                _boss_pg = ShapelyPolygon([(float(p[0]) - ox, float(p[1]) - oy) for p in _boss_loop])
                if not _boss_pg.is_valid:
                    _boss_pg = _boss_pg.buffer(0)
                _boss_buf = _boss_pg.buffer(r, join_style="round", quad_segs=round_quad_segs(r))
                if _boss_buf.geom_type == "MultiPolygon":
                    _boss_buf = max(_boss_buf.geoms, key=lambda g: g.area)
                _boss_ring = [(x, y) for x, y in shapely_orient(_boss_buf, sign=1.0 if ccw_outer else -1.0).exterior.coords]
                if len(_boss_ring) >= 3:
                    if _boss_ring[0] == _boss_ring[-1]:
                        _boss_ring = _boss_ring[:-1]
                    _bcx = sum(p[0] for p in _boss_ring) / len(_boss_ring)
                    _bcy = sum(p[1] for p in _boss_ring) / len(_boss_ring)
                    _bdx, _bdy = _boss_ring[0][0] - _bcx, _boss_ring[0][1] - _bcy
                    _blen = max(1e-6, math.hypot(_bdx, _bdy))
                    _lead = (_boss_ring[0][0] + _bdx / _blen * (d * 0.8 + 1.0), _boss_ring[0][1] + _bdy / _blen * (d * 0.8 + 1.0))
                    add_seg("rapid", (start_xy[0], start_xy[1], safe_z), (_lead[0], _lead[1], safe_z))
                    add_seg("rapid", (_lead[0], _lead[1], safe_z), (_lead[0], _lead[1], boss_h + 2.0))
                    for li in range(1, b_layers + 1):
                        z = round(max(0.0, boss_h - li * ap), 3)
                        is_fin = li == b_layers
                        prev_z = boss_h + 2.0 if li == 1 else round(max(0.0, boss_h - (li - 1) * ap), 3)
                        add_seg("plunge", (_lead[0], _lead[1], prev_z), (_lead[0], _lead[1], z), feed=op.feed_z, pass_role="lead_in")
                        add_seg("cut", (_lead[0], _lead[1], z), (_boss_ring[0][0], _boss_ring[0][1], z), feed=feed_lead_in, pass_role="lead_in")
                        _prev = (_boss_ring[0][0], _boss_ring[0][1], z)
                        for _p in _boss_ring[1:]:
                            add_seg("cut", _prev, (_p[0], _p[1], z), feed=feed_finish if is_fin else feed_rough, pass_role="finish" if is_fin else "rough")
                            _prev = (_p[0], _p[1], z)
                        add_seg("cut", _prev, (_lead[0], _lead[1], z), feed=feed_lead_in, pass_role="lead_in")
                    add_seg("rapid", (_lead[0], _lead[1], 0.0), (_lead[0], _lead[1], safe_z))
                    return segs

        bhw = (feature.length or 30.0) / 2.0 + r
        bhh = (feature.width or 20.0) / 2.0 + r
        lx_in = fx - bhw - d * 0.8
        ly_in = fy - bhh
        add_seg("rapid", (start_xy[0], start_xy[1], safe_z), (lx_in, ly_in, safe_z))
        add_seg("rapid", (lx_in, ly_in, safe_z), (lx_in, ly_in, boss_h + 2.0))
        for li in range(1, b_layers + 1):
            z = round(max(0.0, boss_h - li * ap), 3)
            is_fin = li == b_layers
            add_seg("plunge", (lx_in, ly_in, boss_h + 2.0 if li == 1 else round(max(0.0, boss_h - (li - 1) * ap), 3)), (lx_in, ly_in, z), feed=op.feed_z, pass_role="lead_in")
            b_pts = (
                [
                    (fx - bhw, fy - bhh, z),
                    (fx - bhw, fy + bhh, z),
                    (fx + bhw, fy + bhh, z),
                    (fx + bhw, fy - bhh, z),
                    (fx - bhw, fy - bhh, z),
                    (lx_in, ly_in, z),
                ]
                if not ccw_outer
                else [
                    (fx - bhw, fy - bhh, z),
                    (fx + bhw, fy - bhh, z),
                    (fx + bhw, fy + bhh, z),
                    (fx - bhw, fy + bhh, z),
                    (fx - bhw, fy - bhh, z),
                    (lx_in, ly_in, z),
                ]
            )
            prev = (lx_in, ly_in, z)
            for p in b_pts:
                add_seg("cut", prev, p, feed=feed_finish if is_fin else feed_rough, pass_role="finish" if is_fin else "rough")
                prev = p
        add_seg("rapid", (lx_in, ly_in, 0.0), (lx_in, ly_in, safe_z))
        return segs

    if op.op_type in ("engrave_text", "engrave_image"):
        # 文字雕刻 / 图片线稿与浮雕雕刻：自动按 A3 钢安全单层刻深分层雕刻
        if op.op_type == "engrave_text":
            strokes, _, _ = generate_text_engrave_strokes(
                feature.engrave_text or "NC-01",
                feature.engrave_font_size or 8.0,
                feature.depth or 0.25,
            )
        else:
            strokes = feature.engrave_strokes

        if not strokes:
            return segs

        total_depth = max(0.08, abs(feature.depth or 0.25))
        max_pass_depth = max(0.08, op.step_down)
        # 灰度浮雕一次扫描到位（已自带起伏 Z），线稿/刻字若深度超单层限制则自动分层防崩尖
        is_relief = op.op_type == "engrave_image" and feature.engrave_mode == "relief_raster"
        layers = 1 if is_relief else max(1, math.ceil(total_depth / max_pass_depth))
        retract_z = min(safe_z, 3.0)

        for li in range(1, layers + 1):
            scale = 1.0 if is_relief else (li / layers)
            for stroke in strokes:
                if len(stroke) < 2:
                    continue
                sx0 = fx + stroke[0][0]
                sy0 = fy + stroke[0][1]
                sz0 = stroke[0][2] * scale
                add_seg("rapid", (sx0, sy0, retract_z), (sx0, sy0, 1.5))
                add_seg("plunge", (sx0, sy0, 1.5), (sx0, sy0, sz0))
                prev = (sx0, sy0, sz0)
                for pt in stroke[1:]:
                    nx = fx + pt[0]
                    ny = fy + pt[1]
                    nz = pt[2] * scale
                    add_seg("engrave", prev, (nx, ny, nz))
                    prev = (nx, ny, nz)
                add_seg("rapid", prev, (prev[0], prev[1], retract_z))
        add_seg("rapid", (fx, fy, retract_z), (fx, fy, safe_z))
        return segs

    # contour_finish 外轮廓（支持圆形法兰原生 G02 整圆、L型异型轮廓、抱箍异型轮廓与矩形轮廓！）
    wall_al = feature.wall_finish_allowance if op.anti_witness_mark else 0.0
    cx = part.length_x / 2.0 - ox
    cy = part.width_y / 2.0 - oy
    layers = max(1, math.ceil(abs(z_bottom) / ap))

    if part.part_shape == "circular":
        # 真正的圆形外轮廓：先用同心圆向外清掉方毛坯四角的余料，再 G02/G03 整圆精修！
        part_rad = min(part.length_x, part.width_y) / 2.0
        rough_rad = part_rad + r + wall_al
        fin_rad = part_rad + r

        # 外圈余料清除圈：方毛坯四角离圆心最远；从外圈往里按步距铺满同心圆，避免只切一圈、四角留大块
        rough_radii = [rough_rad]
        if part.has_stock is not False:
            _stock_corner = math.hypot(
                max(part.length_x / 2.0, part.stock_x / 2.0),
                max(part.width_y / 2.0, part.stock_y / 2.0),
            )
            _outer_r = _stock_corner - r + 0.5
            _rr = _outer_r
            _step = max(0.5, ae * 0.9)
            while _rr > rough_rad + max(0.2, _step * 0.8) and len(rough_radii) < 30:
                rough_radii.append(round(_rr, 3))
                _rr -= _step
        rough_radii = sorted(set(round(x, 3) for x in rough_radii), reverse=True)

        _cur_sx, _cur_sy = start_xy[0], start_xy[1]
        for rr in rough_radii:
            entry_x = cx + rr + d * 0.8
            add_seg("rapid", (_cur_sx, _cur_sy, safe_z), (entry_x, cy, safe_z))
            add_seg("rapid", (entry_x, cy, safe_z), (entry_x, cy, 2.0))
            for li in range(1, layers + 1):
                z = max(z_bottom, -li * ap)
                add_seg("plunge", (entry_x, cy, 2.0 if li == 1 else max(z_bottom, -(li - 1) * ap)), (entry_x, cy, z))
                add_seg("cut", (entry_x, cy, z), (cx + rr, cy, z), feed=feed_lead_in, pass_role="lead_in")
                emit_full_circle(cx, cy, rr, z, z, ccw=ccw_outer, feed=feed_rough, pass_role="rough")
                add_seg("cut", (cx + rr, cy, z), (entry_x, cy, z), feed=feed_lead_in, pass_role="lead_in")
            add_seg("rapid", (entry_x, cy, z_bottom), (entry_x, cy, safe_z))
            _cur_sx, _cur_sy = entry_x, cy

        if op.anti_witness_mark:
            arc_r = min(3.0, d * 0.5)
            passes = 2 if op.spring_pass else 1
            comp_on = comp_dir_code if op.use_cutter_comp else None
            comp_off = "G40" if op.use_cutter_comp else None
            for pass_i in range(passes):
                p_feed = feed_spring if pass_i == 1 else feed_finish
                p_role = "spring" if pass_i == 1 else "finish"
                w_pt = (cx + fin_rad, cy, z_bottom)
                if not ccw_outer:
                    # 外圆顺时针 CW（M03 顺铣 / M04 逆铣）：从上方切向 G02 弧切入，下方切向 G02 弧切出
                    e_far = (cx + fin_rad + arc_r + 3.0, cy + arc_r, z_bottom)
                    e_arc = (cx + fin_rad + arc_r, cy + arc_r, z_bottom)
                    exit_pt = (cx + fin_rad + arc_r, cy - arc_r, z_bottom)
                    lead_kind = "arc_cw"
                    in_i, out_i = -arc_r, arc_r
                else:
                    # 外圆逆时针 CCW（M03 逆铣 / M04 顺铣）：从下方切向 G03 弧切入，上方切向 G03 弧切出
                    e_far = (cx + fin_rad + arc_r + 3.0, cy - arc_r, z_bottom)
                    e_arc = (cx + fin_rad + arc_r, cy - arc_r, z_bottom)
                    exit_pt = (cx + fin_rad + arc_r, cy + arc_r, z_bottom)
                    lead_kind = "arc_ccw"
                    in_i, out_i = -arc_r, arc_r
                add_seg("rapid", (e_far[0], e_far[1], safe_z), (e_far[0], e_far[1], 2.0))
                add_seg("plunge", (e_far[0], e_far[1], 2.0), e_far)
                add_seg("cut", e_far, e_arc, comp=comp_on, feed=feed_lead_in, pass_role="lead_in")
                if use_arcs:
                    add_seg(lead_kind, e_arc, w_pt, i_off=in_i, j_off=0.0, feed=feed_lead_in, pass_role="lead_in")
                else:
                    add_seg("cut", e_arc, w_pt, feed=feed_lead_in, pass_role="lead_in")
                emit_full_circle(cx, cy, fin_rad, z_bottom, z_bottom, ccw=ccw_outer, feed=p_feed, pass_role=p_role)
                if use_arcs:
                    add_seg(lead_kind, w_pt, exit_pt, i_off=out_i, j_off=0.0, feed=feed_lead_in, pass_role="lead_in")
                else:
                    add_seg("cut", w_pt, exit_pt, feed=feed_lead_in, pass_role="lead_in")
                add_seg("cut", exit_pt, (exit_pt[0] + 3.0, exit_pt[1], z_bottom), comp=comp_off, feed=feed_lead_in, pass_role="lead_in")
                add_seg("rapid", (exit_pt[0] + 3.0, exit_pt[1], z_bottom), (exit_pt[0] + 3.0, exit_pt[1], safe_z))
        return segs

    # 矩形件四角 R（edge_fillet / corner_fillets）也要进外轮廓：否则 3D/2D 有 R、刀路却切尖角
    _rect_round = min(part.edge_fillet or 0.0, part.length_x * 0.25, part.width_y * 0.25)
    if _rect_round <= 0.05 and part.part_shape == "rectangular":
        _rect_round = min(feature.corner_radius or 0.0, part.length_x * 0.25, part.width_y * 0.25)
    _rect_cf = part.corner_fillets or {}
    _has_rect_fillets = part.part_shape == "rectangular" and (
        _rect_round > 0.05 or any(float(v or 0.0) > 0.05 for v in _rect_cf.values())
    )

    if (part.part_shape in ("freeform", "clamp_profile", "l_shaped") or _has_rect_fillets) and HAS_SHAPELY:
        # 任意歪歪扭扭的自由异形外轮廓（机械手弯钩夹爪、抱箍、任意复杂 STEP 提取外环）、
        # 以及带四角 R 的矩形：用 Shapely 2D 等距偏置生成贴合真实曲线的多道开粗 + 全刃侧铣精修！
        if part.part_shape == "freeform" and len(part.outline_points) >= 3:
            raw_poly_pts = [(float(p[0]), float(p[1])) for p in part.outline_points]
        elif part.part_shape == "l_shaped":
            _lx, _ly = part.length_x, part.width_y
            _cx45, _cy45 = _lx * 0.45, _ly * 0.45
            raw_poly_pts = [
                (0.0, 0.0), (_lx, 0.0), (_lx, _ly - _cy45),
                (_lx - _cx45, _ly - _cy45), (_lx - _cx45, _ly), (0.0, _ly),
            ]
        elif part.part_shape == "rectangular":
            lx, ly = part.length_x, part.width_y
            _r_fl = max(0.0, float(_rect_cf.get("fl", _rect_round)))
            _r_fr = max(0.0, float(_rect_cf.get("fr", _rect_round)))
            _r_br = max(0.0, float(_rect_cf.get("br", _rect_round)))
            _r_bl = max(0.0, float(_rect_cf.get("bl", _rect_round)))
            raw_poly_pts = []
            for _ccx, _ccy, _rr, _a0 in (
                (_r_fl, _r_fl, _r_fl, math.pi),
                (lx - _r_fr, _r_fr, _r_fr, 1.5 * math.pi),
                (lx - _r_br, ly - _r_br, _r_br, 0.0),
                (_r_bl, ly - _r_bl, _r_bl, 0.5 * math.pi),
            ):
                if _rr <= 0.05:
                    raw_poly_pts.append((_ccx, _ccy))
                    continue
                # 圆角按弦高 ≤0.01mm 自适应采样（旧版固定 6 点/90° → 大 R 角是折线）
                _qs = arc_segment_count(_rr, math.pi / 2.0)
                for _j in range(_qs + 1):
                    _ang = _a0 + (math.pi / 2.0) * (_j / _qs)
                    raw_poly_pts.append((_ccx + _rr * math.cos(_ang), _ccy + _rr * math.sin(_ang)))
        else:
            # clamp_profile 抱箍异形轮廓离散化
            lx, ly = part.length_x, part.width_y
            rad = ly / 2.0
            ear_top = ly - 4.0
            ear_bot = 4.0
            raw_poly_pts = [(lx, ear_bot), (lx, ear_top), (rad, ear_top), (rad, ly)]
            # 抱箍半圆按弦高 ≤0.01mm 自适应（旧版固定 16 段 → 大半径是折线）
            _n_clamp = arc_segment_count(rad, math.pi)
            for k in range(1, _n_clamp):
                ang = math.pi / 2.0 + math.pi * (k / _n_clamp)
                raw_poly_pts.append((rad + rad * math.cos(ang), rad + rad * math.sin(ang)))
            raw_poly_pts.append((rad, ear_bot))

        base_poly0 = ShapelyPolygon(raw_poly_pts)
        if not base_poly0.is_valid:
            base_poly0 = base_poly0.buffer(0)
        base_poly = base_poly0

        def build_offset_ring(offset_dist: float, ccw_dir: bool, poly=None) -> list[tuple[float, float]]:
            buffered = (poly if poly is not None else base_poly).buffer(offset_dist, join_style="round", quad_segs=round_quad_segs(abs(offset_dist)))
            # 若偏置产生多个壳，取面积最大的外环
            if buffered.geom_type == "MultiPolygon":
                buffered = max(buffered.geoms, key=lambda g: g.area)
            # orient sign=+1.0 为 CCW，sign=-1.0 为 CW（已由 ccw_outer 综合 M03/M04 与顺逆铣决定）
            oriented = shapely_orient(buffered, sign=1.0 if ccw_dir else -1.0)
            return [(x - ox, y - oy) for x, y in oriented.exterior.coords]

        # 多道径向步距去毛坯多余外料（防止第一刀吃料过猛）+ 留 wall_al 精修余量。
        # 不能只看外接余量并截断 3 圈：L 型缺口/异形凹口离轮廓很远，必须按“毛坯角到轮廓的最大距离”铺圈。
        _sx0 = (part.length_x - part.stock_x) / 2.0
        _sx1 = part.length_x - _sx0
        _sy0 = (part.width_y - part.stock_y) / 2.0
        _sy1 = part.width_y - _sy0
        _max_stock_d = max(
            base_poly.distance(ShapelyPoint(_px, _py))
            for _px, _py in ((_sx0, _sy0), (_sx1, _sy0), (_sx1, _sy1), (_sx0, _sy1))
        )
        _extra_need = max(0.0, _max_stock_d - (r + wall_al))
        radial_passes = max(1, min(60, int(math.ceil(_extra_need / max(ae, 1.0))) + 1))

        for rp in range(radial_passes - 1, -1, -1):
            cur_offset = r + wall_al + rp * max(ae, 1.0)
            lead_ring = build_offset_ring(cur_offset, ccw_outer, base_poly0)
            if len(lead_ring) < 3:
                continue
            lead_x = lead_ring[0][0] - d * 0.7
            lead_y = lead_ring[0][1] - d * 0.4
            add_seg("rapid", (lead_x, lead_y, safe_z), (lead_x, lead_y, 2.0))
            for li in range(1, layers + 1):
                z = max(z_bottom, -li * ap)
                ring = build_offset_ring(cur_offset, ccw_outer)
                if len(ring) < 3:
                    continue
                add_seg("plunge", (lead_x, lead_y, 2.0 if li == 1 else max(z_bottom, -(li - 1) * ap)), (lead_x, lead_y, z))
                prev = (lead_x, lead_y, z)
                for px, py in ring:
                    add_seg("cut", prev, (px, py, z), feed=feed_rough, pass_role="rough")
                    prev = (px, py, z)
                add_seg("cut", prev, (lead_x, lead_y, z), feed=feed_lead_in, pass_role="lead_in")
            add_seg("rapid", (lead_x, lead_y, z_bottom), (lead_x, lead_y, safe_z))

        # 全刃深顺/逆铣侧铣精修 + 切向重叠 + 独立精修进给 + G41/G42 刀补 + 可选弹簧光刀
        if op.anti_witness_mark:
            fin_ring = build_offset_ring(r, ccw_outer)
            if len(fin_ring) >= 3:
                passes = 2 if op.spring_pass else 1
                comp_on = comp_dir_code if op.use_cutter_comp else None
                comp_off = "G40" if op.use_cutter_comp else None
                lx0, ly0 = fin_ring[0][0] - d * 0.8, fin_ring[0][1] - d * 0.5
                for pass_i in range(passes):
                    p_feed = feed_spring if pass_i == 1 else feed_finish
                    p_role = "spring" if pass_i == 1 else "finish"
                    add_seg("rapid", (lx0, ly0, safe_z), (lx0, ly0, 2.0))
                    add_seg("plunge", (lx0, ly0, 2.0), (lx0, ly0, z_bottom))
                    add_seg("cut", (lx0, ly0, z_bottom), (fin_ring[0][0], fin_ring[0][1], z_bottom), comp=comp_on, feed=feed_lead_in, pass_role="lead_in")
                    prev = (fin_ring[0][0], fin_ring[0][1], z_bottom)
                    for px, py in fin_ring[1:]:
                        add_seg("cut", prev, (px, py, z_bottom), feed=p_feed, pass_role=p_role)
                        prev = (px, py, z_bottom)
                    # 切向多走 1 段消除接刀纹再安全退刀取消 G40
                    add_seg("cut", prev, (fin_ring[1][0], fin_ring[1][1], z_bottom), feed=p_feed, pass_role=p_role)
                    add_seg("cut", (fin_ring[1][0], fin_ring[1][1], z_bottom), (lx0, ly0, z_bottom), comp=comp_off, feed=feed_lead_in, pass_role="lead_in")
                    add_seg("rapid", (lx0, ly0, z_bottom), (lx0, ly0, safe_z))
        return segs

    if part.part_shape == "l_shaped":
        # 真正的 L 型 6 边异型外轮廓（右上角缺口，绝不按外接矩形空切！）
        lx, ly = part.length_x, part.width_y
        cut_x = lx * 0.45
        cut_y = ly * 0.45
        off = r + wall_al
        # 默认顺时针 CW（ccw_outer=False）
        l_pts = [
            (-ox - off, -oy - off),
            (-ox - off, ly - oy + off),
            (lx - cut_x - ox + off, ly - oy + off),
            (lx - cut_x - ox + off, ly - cut_y - oy + off),
            (lx - ox + off, ly - cut_y - oy + off),
            (lx - ox + off, -oy - off),
            (-ox - off, -oy - off),
        ]
        if ccw_outer:
            l_pts = list(reversed(l_pts))
        lead_x, lead_y = l_pts[0][0] - d * 0.8, l_pts[0][1]
        add_seg("rapid", (lead_x, lead_y, safe_z), (lead_x, lead_y, 2.0))
        for li in range(1, layers + 1):
            z = max(z_bottom, -li * ap)
            add_seg("plunge", (lead_x, lead_y, 2.0 if li == 1 else max(z_bottom, -(li - 1) * ap)), (lead_x, lead_y, z))
            prev = (lead_x, lead_y, z)
            for px, py in l_pts:
                add_seg("cut", prev, (px, py, z), feed=feed_rough, pass_role="rough")
                prev = (px, py, z)
            add_seg("cut", prev, (lead_x, lead_y, z), feed=feed_lead_in, pass_role="lead_in")
        add_seg("rapid", (lead_x, lead_y, z_bottom), (lead_x, lead_y, safe_z))
        return segs

    half_x_rough = part.length_x / 2.0 + r + wall_al
    half_y_rough = part.width_y / 2.0 + r + wall_al
    # 保证外轮廓下刀点在毛坯实际外缘之外至少 5mm 纯空气区，绝不扎进毛坯余料！
    stock_outer_x = part.stock_x / 2.0 + r + 5.0
    lead_in_x = cx - max(half_x_rough + d * 0.9, stock_outer_x)
    lead_in_y = cy - half_y_rough - d * 0.4

    if math.hypot(lead_in_x - start_xy[0], lead_in_y - start_xy[1]) > 0.1:
        add_seg("rapid", (start_xy[0], start_xy[1], safe_z), (lead_in_x, lead_in_y, safe_z))
    add_seg("rapid", (lead_in_x, lead_in_y, safe_z), (lead_in_x, lead_in_y, 2.0))
    for li in range(1, layers + 1):
        z = max(z_bottom, -li * ap)
        add_seg("plunge", (lead_in_x, lead_in_y, 2.0 if li == 1 else max(z_bottom, -(li - 1) * ap)), (lead_in_x, lead_in_y, z))
        pts = (
            [
                (cx - half_x_rough, cy - half_y_rough, z),
                (cx - half_x_rough, cy + half_y_rough, z),
                (cx + half_x_rough, cy + half_y_rough, z),
                (cx + half_x_rough, cy - half_y_rough, z),
                (cx - half_x_rough, cy - half_y_rough, z),
                (lead_in_x, lead_in_y, z),
            ]
            if not ccw_outer
            else [
                (cx - half_x_rough, cy - half_y_rough, z),
                (cx + half_x_rough, cy - half_y_rough, z),
                (cx + half_x_rough, cy + half_y_rough, z),
                (cx - half_x_rough, cy + half_y_rough, z),
                (cx - half_x_rough, cy - half_y_rough, z),
                (lead_in_x, lead_in_y, z),
            ]
        )
        prev = (lead_in_x, lead_in_y, z)
        for p in pts:
            add_seg("cut", prev, p, feed=feed_rough, pass_role="rough")
            prev = p
    add_seg("rapid", (lead_in_x, lead_in_y, z_bottom), (lead_in_x, lead_in_y, safe_z))

    if op.anti_witness_mark:
        hx = part.length_x / 2.0 + r
        hy = part.width_y / 2.0 + r
        arc_r = min(3.0, d * 0.5)
        passes = 2 if op.spring_pass else 1
        comp_on = comp_dir_code if op.use_cutter_comp else None
        comp_off = "G40" if op.use_cutter_comp else None
        for pass_i in range(passes):
            p_feed = feed_spring if pass_i == 1 else feed_finish
            p_role = "spring" if pass_i == 1 else "finish"
            wall_entry = (cx - hx, cy, z_bottom)
            if not ccw_outer:
                # 外轮廓顺时针 CW（M03 顺铣 / M04 逆铣）
                entry_far = (cx - hx - arc_r - 3.0, cy - arc_r, z_bottom)
                entry_arc_start = (cx - hx - arc_r, cy - arc_r, z_bottom)
                add_seg("rapid", (entry_far[0], entry_far[1], safe_z), (entry_far[0], entry_far[1], 2.0))
                add_seg("plunge", (entry_far[0], entry_far[1], 2.0), entry_far)
                add_seg("cut", entry_far, entry_arc_start, comp=comp_on, feed=feed_lead_in, pass_role="lead_in")
                if use_arcs:
                    add_seg("arc_cw", entry_arc_start, wall_entry, i_off=0.0, j_off=arc_r, feed=feed_lead_in, pass_role="lead_in")
                else:
                    add_seg("cut", entry_arc_start, wall_entry, feed=feed_lead_in, pass_role="lead_in")

                fin_pts = [
                    (cx - hx, cy + hy, z_bottom),
                    (cx + hx, cy + hy, z_bottom),
                    (cx + hx, cy - hy, z_bottom),
                    (cx - hx, cy - hy, z_bottom),
                    (cx - hx, cy + 2.5, z_bottom),  # 2.5mm 重叠消除接刀纹
                ]
                prev = wall_entry
                for p in fin_pts:
                    add_seg("cut", prev, p, feed=p_feed, pass_role=p_role)
                    prev = p
                exit_arc_end = (cx - hx - arc_r, cy + 2.5 + arc_r, z_bottom)
                if use_arcs:
                    add_seg("arc_cw", prev, exit_arc_end, i_off=-arc_r, j_off=0.0, feed=feed_lead_in, pass_role="lead_in")
                else:
                    add_seg("cut", prev, exit_arc_end, feed=feed_lead_in, pass_role="lead_in")
                add_seg("cut", exit_arc_end, (exit_arc_end[0] - 3.0, exit_arc_end[1], z_bottom), comp=comp_off, feed=feed_lead_in, pass_role="lead_in")
                add_seg("rapid", (exit_arc_end[0] - 3.0, exit_arc_end[1], z_bottom), (exit_arc_end[0] - 3.0, exit_arc_end[1], safe_z))
            else:
                # 外轮廓逆时针 CCW（M03 逆铣 / M04 顺铣）
                entry_far = (cx - hx - arc_r - 3.0, cy + arc_r, z_bottom)
                entry_arc_start = (cx - hx - arc_r, cy + arc_r, z_bottom)
                add_seg("rapid", (entry_far[0], entry_far[1], safe_z), (entry_far[0], entry_far[1], 2.0))
                add_seg("plunge", (entry_far[0], entry_far[1], 2.0), entry_far)
                add_seg("cut", entry_far, entry_arc_start, comp=comp_on, feed=feed_lead_in, pass_role="lead_in")
                if use_arcs:
                    add_seg("arc_ccw", entry_arc_start, wall_entry, i_off=0.0, j_off=-arc_r, feed=feed_lead_in, pass_role="lead_in")
                else:
                    add_seg("cut", entry_arc_start, wall_entry, feed=feed_lead_in, pass_role="lead_in")

                fin_pts = [
                    (cx - hx, cy - hy, z_bottom),
                    (cx + hx, cy - hy, z_bottom),
                    (cx + hx, cy + hy, z_bottom),
                    (cx - hx, cy + hy, z_bottom),
                    (cx - hx, cy - 2.5, z_bottom),  # 2.5mm 重叠消除接刀纹
                ]
                prev = wall_entry
                for p in fin_pts:
                    add_seg("cut", prev, p, feed=p_feed, pass_role=p_role)
                    prev = p
                exit_arc_end = (cx - hx - arc_r, cy - 2.5 - arc_r, z_bottom)
                if use_arcs:
                    add_seg("arc_ccw", prev, exit_arc_end, i_off=-arc_r, j_off=0.0, feed=feed_lead_in, pass_role="lead_in")
                else:
                    add_seg("cut", prev, exit_arc_end, feed=feed_lead_in, pass_role="lead_in")
                add_seg("cut", exit_arc_end, (exit_arc_end[0] - 3.0, exit_arc_end[1], z_bottom), comp=comp_off, feed=feed_lead_in, pass_role="lead_in")
                add_seg("rapid", (exit_arc_end[0] - 3.0, exit_arc_end[1], z_bottom), (exit_arc_end[0] - 3.0, exit_arc_end[1], safe_z))
    return segs
