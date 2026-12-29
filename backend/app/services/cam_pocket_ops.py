"""从 cam_engine.py 拆出的型腔开粗（带岛/自适应摆线/环切）与直槽/曲槽刀路生成模块。"""
from __future__ import annotations

import math
from typing import Any, Callable, Optional

try:
    from shapely.geometry import LineString as _LineString
    from shapely.geometry import Point as ShapelyPoint
    from shapely.geometry import Polygon as ShapelyPolygon
    from shapely.geometry import box as _sbox
    from shapely.geometry.polygon import orient as shapely_orient
    from shapely.ops import unary_union as _unary_union

    HAS_SHAPELY = True
except Exception:
    HAS_SHAPELY = False

from app.models.schemas import FeatureItem, OperationPlan, PartModel, ToolpathSegment
from app.services.arc_sampling import round_quad_segs
from app.services.surface_toolpath import _depth_layer_zs


def build_pocket_or_slot_toolpath(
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
    """处理 pocket_adaptive 与 slot_mill；未命中返回 None。"""
    if op.op_type in ("pocket_adaptive", "slot_mill"):
        # 带岛（型腔内凸台）型腔：Shapely 轮廓并行环切，刀心必须避开凸台外扩刀半径+0.3 的禁区
        if op.op_type == "pocket_adaptive" and HAS_SHAPELY:
            try:
                _pkt_pts = [(float(p[0]) - ox, float(p[1]) - oy) for p in _skip_outline_points(feature)]
                if len(_pkt_pts) >= 3:
                    _pkt_geom = ShapelyPolygon(_pkt_pts)
                    if not _pkt_geom.is_valid:
                        _pkt_geom = _pkt_geom.buffer(0)
                    _isle_geoms = []
                    for _bf in part.features:
                        if not _bf.enabled or _bf.type != "boss":
                            continue
                        _bpts = [(float(p[0]) - ox, float(p[1]) - oy) for p in _skip_outline_points(_bf)]
                        if len(_bpts) < 3:
                            continue
                        _bg = ShapelyPolygon(_bpts)
                        if not _bg.is_valid:
                            _bg = _bg.buffer(0)
                        if _bg.area > 0.01 and _pkt_geom.intersects(_bg):
                            _isle_geoms.append(_bg)
                    if _isle_geoms:
                        _allowed = _pkt_geom.buffer(-(d / 2.0) - 0.05, join_style="round", quad_segs=round_quad_segs(d / 2.0 + 0.05))
                        for _ig in _isle_geoms:
                            _allowed = _allowed.difference(_ig.buffer(d / 2.0 + 0.3, join_style="round", quad_segs=round_quad_segs(d / 2.0 + 0.3)))
                        if _allowed.is_empty or _allowed.area < 0.05:
                            op.status = "error"
                            op.messages.append("型腔内有凸台岛，避让后没有可下刀空间 → 请改小刀或调整凸台/型腔尺寸。")
                            return segs
                        _rings: list[list[tuple[float, float]]] = []
                        _cr = _allowed
                        _step = max(1.0, float(ae))
                        for _k in range(40):
                            if _cr.is_empty:
                                break
                            _polys = [g for g in (list(_cr.geoms) if hasattr(_cr, "geoms") else [_cr]) if g.geom_type == "Polygon"]
                            for _pg in _polys:
                                if _pg.is_empty:
                                    continue
                                _rg0 = list(_pg.exterior.coords)[:-1]
                                if len(_rg0) >= 3:
                                    _rings.append(_rg0)
                                for _intr in _pg.interiors:
                                    _rg1 = list(_intr.coords)[:-1]
                                    if len(_rg1) >= 3:
                                        _rings.append(_rg1)
                            if _cr.area < 0.2:
                                break
                            _cr = _cr.buffer(-_step, join_style="round", quad_segs=round_quad_segs(_step))
                        if _rings:
                            _p0 = _allowed.representative_point()
                            _p0x, _p0y = float(_p0.x), float(_p0.y)
                            _zs2 = _depth_layer_zs(z_bottom, ap)
                            layers = len(_zs2)
                            add_seg("rapid", (start_xy[0], start_xy[1], safe_z), (_p0x, _p0y, safe_z))
                            add_seg("rapid", (_p0x, _p0y, safe_z), (_p0x, _p0y, 2.0))
                            _cur_xy2 = (_p0x, _p0y)
                            for li in range(1, layers + 1):
                                z = _zs2[li - 1]
                                z_prev = 2.0 if li == 1 else _zs2[li - 2]
                                if li > 1:
                                    add_seg("rapid", (_cur_xy2[0], _cur_xy2[1], safe_z), (_p0x, _p0y, safe_z))
                                    add_seg("rapid", (_p0x, _p0y, safe_z), (_p0x, _p0y, z_prev + 0.6))
                                _clr = _allowed.boundary.distance(_p0)
                                _rr = min(d * 0.35, max(0.0, _clr - 0.2))
                                if use_arcs and _rr >= 0.4:
                                    add_seg("plunge", (_p0x, _p0y, z_prev), (_p0x + _rr, _p0y, z_prev), feed=op.feed_z)
                                    emit_full_circle(_p0x, _p0y, _rr, z_prev, z, ccw=ccw_inner, feed=feed_ramp, pass_role="ramp")
                                    _cur_xy2 = (_p0x + _rr, _p0y)
                                else:
                                    add_seg("plunge", (_p0x, _p0y, z_prev), (_p0x, _p0y, z), feed=op.feed_z, pass_role="lead_in")
                                    _cur_xy2 = (_p0x, _p0y)
                                is_fin = li == layers
                                for _rp in _rings:
                                    # 每圈之间抬刀回安全高度再进下一圈：避免 lead 直线横穿中央凸台岛
                                    add_seg("rapid", (_cur_xy2[0], _cur_xy2[1], z), (_cur_xy2[0], _cur_xy2[1], safe_z))
                                    _best_i = min(
                                        range(len(_rp)),
                                        key=lambda _i: (_rp[_i][0] - _cur_xy2[0]) ** 2 + (_rp[_i][1] - _cur_xy2[1]) ** 2,
                                    )
                                    _rrp = _rp[_best_i:] + _rp[:_best_i]
                                    _sx, _sy = _rrp[0]
                                    _nx, _ny = _rrp[1 % len(_rrp)]
                                    _r_entry_z = min(safe_z, z_prev + 0.6)
                                    add_seg("rapid", (_cur_xy2[0], _cur_xy2[1], safe_z), (_sx, _sy, safe_z))
                                    add_seg("rapid", (_sx, _sy, safe_z), (_sx, _sy, _r_entry_z))
                                    # 沿环首边斜坡切入（替代直接垂直扎刀），防平底立铣刀钢件崩刃
                                    if math.hypot(_nx - _sx, _ny - _sy) >= 1.5:
                                        add_seg("cut", (_sx, _sy, _r_entry_z), (_nx, _ny, z), feed=feed_ramp, pass_role="ramp")
                                        add_seg("cut", (_nx, _ny, z), (_sx, _sy, z), feed=feed_ramp, pass_role="lead_in")
                                    else:
                                        add_seg("plunge", (_sx, _sy, _r_entry_z), (_sx, _sy, z), feed=op.feed_z, pass_role="lead_in")
                                    for _pi in range(len(_rrp)):
                                        _q1 = _rrp[_pi]
                                        _q2 = _rrp[(_pi + 1) % len(_rrp)]
                                        add_seg("cut", (_q1[0], _q1[1], z), (_q2[0], _q2[1], z), feed=feed_finish if is_fin else feed_rough, pass_role="finish" if is_fin else "rough")
                                    _cur_xy2 = (_sx, _sy)
                            return segs
            except Exception:
                pass

        # 若为圆弧槽（带有中心弧线轨迹 engrave_strokes），严格沿弧线中心分层斜坡切入与顺逆往复铣槽，绝不把凹弧内侧误切空！
        if op.op_type == "slot_mill" and feature.engrave_strokes and len(feature.engrave_strokes[0]) >= 2:
            raw_curve = [(pt[0] - ox, pt[1] - oy) for pt in feature.engrave_strokes[0]]
            # 贯通槽：两端各超程 (刀半径 + 2mm)，保证槽壁真正导出到边界之外、不留端头毛刺
            if feature.span_axis in ("x", "y") and len(raw_curve) >= 2:
                _ps, _pe = raw_curve[0], raw_curve[-1]
                _dx, _dy = _pe[0] - _ps[0], _pe[1] - _ps[1]
                _plen = math.hypot(_dx, _dy)
                if _plen > 1e-6:
                    # 标准做法：贯通槽端部越界 = 刀半径（刀具中心走过端面，刀刃刚好清到端）
                    _over = d / 2.0 if op.overshoot_mm is None else max(0.0, min(50.0, op.overshoot_mm))
                    _ux, _uy = _dx / _plen, _dy / _plen
                    raw_curve = (
                        [(_ps[0] - _ux * _over, _ps[1] - _uy * _over)]
                        + raw_curve
                        + [(_pe[0] + _ux * _over, _pe[1] + _uy * _over)]
                    )
            slot_w = max(d, feature.width or d)
            side_off = max(0.0, (slot_w - d) / 2.0)
            n_layers = max(1, math.ceil(abs(z_bottom) / max(0.2, ap)))
            z_levels = [round(max(z_bottom, -k * ap), 3) for k in range(1, n_layers + 1)]
            if abs(z_levels[-1] - z_bottom) > 0.01:
                z_levels[-1] = round(z_bottom, 3)

            def _offset_curve(pts: list[tuple[float, float]], off: float) -> list[tuple[float, float]]:
                if abs(off) < 0.05 or len(pts) < 2:
                    return list(pts)
                out: list[tuple[float, float]] = []
                n_pts = len(pts)
                for idx, (px, py) in enumerate(pts):
                    p_prev = pts[max(0, idx - 1)]
                    p_next = pts[min(n_pts - 1, idx + 1)]
                    tx = p_next[0] - p_prev[0]
                    ty = p_next[1] - p_prev[1]
                    tlen = math.hypot(tx, ty)
                    if tlen < 1e-6:
                        out.append((px, py))
                    else:
                        nx, ny = -ty / tlen, tx / tlen
                        out.append((px + nx * off, py + ny * off))
                return out

            curve_start_xy = raw_curve[0]
            add_seg("rapid", (start_xy[0], start_xy[1], safe_z), (curve_start_xy[0], curve_start_xy[1], safe_z))
            add_seg("rapid", (curve_start_xy[0], curve_start_xy[1], safe_z), (curve_start_xy[0], curve_start_xy[1], 2.0))
            cur_z = 2.0
            prev = (curve_start_xy[0], curve_start_xy[1], cur_z)
            for li, z_lvl in enumerate(z_levels):
                curve = raw_curve if li % 2 == 0 else list(reversed(raw_curve))
                p0 = curve[0]
                if li == 0:
                    add_seg("plunge", (p0[0], p0[1], cur_z), (p0[0], p0[1], 0.3), feed=max(op.feed_z * 2, 240), pass_role="ramp")
                    p1 = curve[1]
                    add_seg("cut", (p0[0], p0[1], 0.3), (p1[0], p1[1], z_lvl), feed=feed_ramp, pass_role="ramp")
                    add_seg("cut", (p1[0], p1[1], z_lvl), (p0[0], p0[1], z_lvl), feed=op.feed_xy, pass_role="rough")
                else:
                    p1 = curve[1]
                    add_seg("cut", (p0[0], p0[1], cur_z), (p1[0], p1[1], z_lvl), feed=feed_ramp, pass_role="ramp")
                    add_seg("cut", (p1[0], p1[1], z_lvl), (p0[0], p0[1], z_lvl), feed=op.feed_xy, pass_role="rough")
                prev = (p0[0], p0[1], z_lvl)
                for pt in curve[1:]:
                    nxt = (pt[0], pt[1], z_lvl)
                    add_seg("cut", prev, nxt, feed=op.feed_xy, pass_role="rough")
                    prev = nxt
                if side_off >= 0.12:
                    # 槽宽 > 刀径：只在中心线 + 两侧壁各走一刀会在槽中间留两道未削带（实机仿真会看到）。
                    # 必须按步距在整槽宽度上排满平行偏置交线（含 ±side_off 壁），蛇形往返逐条扫过去。
                    cover_step = max(0.02, min(ae, d * 0.80))
                    n_pass = max(1, int(math.ceil((2.0 * side_off) / cover_step)))
                    off_seq = [-side_off + (2.0 * side_off) * i / n_pass for i in range(n_pass + 1)]
                    off_seq = [o for o in off_seq if abs(o) > max(0.05, d * 0.10)]  # 中心线已走
                    reversed_first = li % 2 == 0
                    for oi, off in enumerate(off_seq):
                        oc = _offset_curve(raw_curve, off)
                        go_rev = reversed_first if oi % 2 == 0 else (not reversed_first)
                        if go_rev:
                            oc = list(reversed(oc))
                        add_seg("cut", prev, (oc[0][0], oc[0][1], z_lvl), feed=feed_lead_in, pass_role="lead_in")
                        prev = (oc[0][0], oc[0][1], z_lvl)
                        for pt in oc[1:]:
                            nxt = (pt[0], pt[1], z_lvl)
                            add_seg(
                                "cut", prev, nxt,
                                feed=feed_finish if oi == len(off_seq) - 1 else op.feed_xy,
                                pass_role="finish" if oi == len(off_seq) - 1 else "rough",
                            )
                            prev = nxt
                    # 退回当前端头中心线，避免下一层斜坡横穿弧口
                    end_center = raw_curve[-1] if li % 2 == 0 else raw_curve[0]
                    add_seg("cut", prev, (end_center[0], end_center[1], z_lvl), feed=feed_lead_in, pass_role="lead_in")
                    prev = (end_center[0], end_center[1], z_lvl)
                cur_z = z_lvl
            add_seg("rapid", (prev[0], prev[1], cur_z), (prev[0], prev[1], safe_z))
            return segs

        # ===== 自适应开粗（摆线清腔）：小切宽 + 摆线环逐行进给，恒定负荷 ===== 
        if (
            op.op_type == "pocket_adaptive"
            and getattr(feature, "pocket_strategy", "ring") == "adaptive"
            and HAS_SHAPELY
        ):
            _ad_done = False
            try:
                from shapely.geometry import LineString as _AdLine

                _ad_pts = [(float(p[0]) - ox, float(p[1]) - oy) for p in _skip_outline_points(feature)]
                if len(_ad_pts) >= 3:
                    _ad_poly = ShapelyPolygon(_ad_pts)
                    if not _ad_poly.is_valid:
                        _ad_poly = _ad_poly.buffer(0)
                    _ad_tool_r = d / 2.0
                    _ad_wall = feature.wall_finish_allowance if op.anti_witness_mark else 0.0
                    _ad_rough = _ad_poly.buffer(-(_ad_tool_r + _ad_wall), join_style="round", quad_segs=round_quad_segs(_ad_tool_r + _ad_wall))
                    _ad_fin_region = _ad_poly.buffer(-_ad_tool_r, join_style="round", quad_segs=round_quad_segs(_ad_tool_r))
                    if getattr(feature, "sketch_clipped", False):
                        # 与常规环切同一思路：sketch_clipped 裁出的工件边界是「开口」不是刀壁，
                        # 裁剪后轮廓贴到工件边界时，许可区并上
                        # 工件矩形 − (工件矩形 − 型腔).buffer(刀半径) → 刀心可到边界为止，但不越界。
                        from shapely.geometry import box as _sbox

                        _ad_rect = _sbox(-ox, -oy, part.length_x - ox, part.width_y - oy)
                        if _ad_poly.distance(_ad_rect.boundary) <= 1e-6:
                            _ad_keep = _ad_rect.difference(_ad_poly)
                            _ad_edge_open_fin = _ad_rect.difference(
                                _ad_keep.buffer(_ad_tool_r, join_style="round", quad_segs=round_quad_segs(_ad_tool_r))
                            )
                            _ad_edge_open_rough = (
                                _ad_rect.difference(
                                    _ad_keep.buffer(
                                        _ad_tool_r + _ad_wall,
                                        join_style="round",
                                        quad_segs=round_quad_segs(_ad_tool_r + _ad_wall),
                                    )
                                )
                                if _ad_wall > 1e-6
                                else _ad_edge_open_fin
                            )
                            _ad_rough = _ad_rough.union(_ad_edge_open_rough)
                            _ad_fin_region = _ad_fin_region.union(_ad_edge_open_fin)
                    _ad_loop_r = max(0.35, min(_ad_tool_r, 0.45 * d))
                    _ad_core = _ad_rough.buffer(-_ad_loop_r, join_style="round", quad_segs=max(8, round_quad_segs(_ad_loop_r)))

                    if (
                        not _ad_rough.is_empty
                        and _ad_rough.area > 0.05
                        and not _ad_core.is_empty
                        and _ad_core.area > 0.05
                    ):
                        _ad_minx, _ad_miny, _ad_maxx, _ad_maxy = _ad_core.bounds
                        _ad_adv = max(0.35, min(float(ae), 0.55 * d, 1.5))
                        _ad_row_step = max(0.5, min(1.6 * d, 1.5 * (_ad_loop_r + _ad_tool_r)))
                        _ad_nrows = max(1, int(math.ceil((_ad_maxy - _ad_miny) / _ad_row_step)) + 1)

                        _ad_rows: list[list[tuple[float, float]]] = []
                        for _ri in range(_ad_nrows):
                            _ry = (
                                (_ad_miny + _ad_maxy) / 2.0
                                if _ad_nrows == 1
                                else _ad_miny + (_ad_maxy - _ad_miny) * _ri / (_ad_nrows - 1)
                            )
                            _hit = _ad_core.intersection(_AdLine([(_ad_minx - 1.0, _ry), (_ad_maxx + 1.0, _ry)]))
                            if _hit.is_empty:
                                continue
                            _hits = list(_hit.geoms) if hasattr(_hit, "geoms") else [_hit]
                            _ints: list[tuple[float, float]] = []
                            for _hg in _hits:
                                if _hg.geom_type != "LineString":
                                    continue
                                _hx = [q[0] for q in _hg.coords]
                                if _hx and max(_hx) - min(_hx) >= 0.05:
                                    _ints.append((min(_hx), max(_hx)))
                            _ints.sort()
                            _centers: list[tuple[float, float]] = []
                            for _xa, _xb in _ints:
                                _span = _xb - _xa
                                if _span < 1e-3:
                                    _centers.append(((_xa + _xb) / 2.0, _ry))
                                else:
                                    _nc = max(2, int(math.ceil(_span / _ad_adv)) + 1)
                                    for _ci in range(_nc):
                                        _centers.append((_xa + _span * _ci / (_nc - 1), _ry))
                            if _centers:
                                _ad_rows.append(_centers)

                        if _ad_rows:
                            _ad_layers = max(1, int(math.ceil(abs(z_bottom) / ap)))
                            _ad_last: tuple[float, float, float] = (start_xy[0], start_xy[1], safe_z)
                            for _li in range(1, _ad_layers + 1):
                                _z = max(z_bottom, -_li * ap)
                                _zp = 0.3 if _li == 1 else max(z_bottom, -(_li - 1) * ap)
                                for _centers in _ad_rows:
                                    _c0x, _c0y = _centers[0]
                                    _sx0 = _c0x + _ad_loop_r
                                    add_seg("rapid", _ad_last, (_sx0, _c0y, safe_z))
                                    add_seg("rapid", (_sx0, _c0y, safe_z), (_sx0, _c0y, _zp))
                                    emit_full_circle(_c0x, _c0y, _ad_loop_r, _zp, _z, ccw=ccw_inner, feed=feed_ramp, pass_role="ramp")
                                    _pcx = _c0x
                                    for _cx, _cy in _centers[1:]:
                                        add_seg(
                                            "cut",
                                            (_pcx + _ad_loop_r, _c0y, _z),
                                            (_cx + _ad_loop_r, _cy, _z),
                                            feed=feed_rough,
                                            pass_role="rough",
                                        )
                                        emit_full_circle(_cx, _cy, _ad_loop_r, _z, _z, ccw=ccw_inner, feed=feed_rough, pass_role="rough")
                                        _pcx = _cx
                                    _ad_last = (_pcx + _ad_loop_r, _c0y, _z)
                                    add_seg("rapid", _ad_last, (_ad_last[0], _ad_last[1], safe_z))
                                    _ad_last = (_ad_last[0], _ad_last[1], safe_z)

                            # 最后一层沿允许边界绕一圈精修（去掉 wall_finish_allowance 余量）
                            _ad_fin_polys = (
                                list(_ad_fin_region.geoms)
                                if hasattr(_ad_fin_region, "geoms")
                                else [_ad_fin_region]
                            )
                            _ad_fin_polys = [g for g in _ad_fin_polys if g is not None and g.geom_type == "Polygon"]
                            if _ad_fin_polys:
                                _ad_fin_poly = max(_ad_fin_polys, key=lambda g: g.area)
                                _ad_fc = [(float(q[0]), float(q[1])) for q in list(_ad_fin_poly.exterior.coords)[:-1]]
                                if len(_ad_fc) >= 3:
                                    _fin_r_z = min(safe_z, 2.0)
                                    add_seg("rapid", _ad_last, (_ad_fc[0][0], _ad_fc[0][1], safe_z))
                                    add_seg("rapid", (_ad_fc[0][0], _ad_fc[0][1], safe_z), (_ad_fc[0][0], _ad_fc[0][1], _fin_r_z))
                                    add_seg("plunge", (_ad_fc[0][0], _ad_fc[0][1], _fin_r_z), (_ad_fc[0][0], _ad_fc[0][1], z_bottom), feed=feed_ramp, pass_role="lead_in")
                                    for _fi in range(len(_ad_fc)):
                                        _fp1 = _ad_fc[_fi]
                                        _fp2 = _ad_fc[(_fi + 1) % len(_ad_fc)]
                                        add_seg(
                                            "cut",
                                            (_fp1[0], _fp1[1], z_bottom),
                                            (_fp2[0], _fp2[1], z_bottom),
                                            feed=feed_finish,
                                            pass_role="finish",
                                        )
                                    _ad_last = (_ad_fc[0][0], _ad_fc[0][1], z_bottom)
                            _ad_done = True
            except Exception:
                _ad_done = False

            if _ad_done:
                return segs
            op.messages.append("自适应摆线开粗空间不足（刀具偏大 / 型腔偏窄）→ 已回退常规环切。")
            if "自适应摆线开粗" in (op.strategy_desc or ""):
                op.strategy_desc = op.strategy_desc.replace("【自适应摆线开粗】", "【常规环切·自适应空间不足已回退】")

        # 若为六边形 / 自由多边形草图切除型腔，按真实多边形轮廓向内偏置生成同心环切与精修刀路（绝不切成矩形！）
        if feature.polygon_points and len(feature.polygon_points) >= 3:
            poly_local = [(pt[0] - ox, pt[1] - oy) for pt in feature.polygon_points]
            cx_p = sum(p[0] for p in poly_local) / len(poly_local)
            cy_p = sum(p[1] for p in poly_local) / len(poly_local)
            # 统一顶点绕序与顺/逆铣方向一致
            area2 = sum(
                poly_local[i][0] * poly_local[(i + 1) % len(poly_local)][1]
                - poly_local[(i + 1) % len(poly_local)][0] * poly_local[i][1]
                for i in range(len(poly_local))
            )
            if (ccw_inner and area2 < 0) or (not ccw_inner and area2 > 0):
                poly_local.reverse()

            # 计算中心到各顶点最小距离，按刀具半径向内缩进生成安全多边形切削边界
            min_rad = min(math.hypot(p[0] - cx_p, p[1] - cy_p) for p in poly_local)
            tool_r = d / 2.0
            # 用 Shapely 真·等距内缩（buffer(-刀半径)）；旧版“向质心等比缩放”只对正多边形近似成立，
            # 对圆角矩形/不规则多边形会过切或欠切。
            _center_region = None
            try:
                _pp = ShapelyPolygon(poly_local)
                if not _pp.is_valid:
                    _pp = _pp.buffer(0)
                _pp = shapely_orient(_pp, sign=1.0 if ccw_inner else -1.0)
                _cr = _pp.buffer(-tool_r, join_style="round", quad_segs=round_quad_segs(tool_r))
                if getattr(feature, "sketch_clipped", False):
                    # sketch_clipped 裁出的工件边界是「开口」不是刀壁：若把裁剪直边也当墙
                    # 做 buffer(-刀半径)，圆弧与边界相交处的内尖角刀半径进不去 → 留残料。
                    # 仅当裁剪后轮廓确实贴到工件边界时，启用边界开口许可区：
                    # 工件矩形内「到保留材料 (矩形 − 型腔) 的距离 ≥ 刀半径」的点；
                    # 刀心可到边界为止，但不越过边界，也不啃伤型腔外的材料。
                    from shapely.geometry import box as _sbox

                    _rect_local = _sbox(-ox, -oy, part.length_x - ox, part.width_y - oy)
                    if _pp.distance(_rect_local.boundary) <= 1e-6:
                        _keep_mat = _rect_local.difference(_pp)
                        _edge_open = _rect_local.difference(
                            _keep_mat.buffer(tool_r, join_style="round", quad_segs=round_quad_segs(tool_r))
                        )
                        _cr = _cr.union(_edge_open)
                if _cr.geom_type == "MultiPolygon":
                    _cr = max(_cr.geoms, key=lambda g: g.area)
                if not _cr.is_empty:
                    _center_region = _cr
                    outer_poly = [(float(x), float(y)) for x, y in list(_cr.exterior.coords)[:-1]]
            except Exception:
                _center_region = None
            if _center_region is None:
                inset_ratio = max(0.18, (min_rad - tool_r) / max(min_rad, 0.5))
                outer_poly = [
                    (cx_p + (p[0] - cx_p) * inset_ratio, cy_p + (p[1] - cy_p) * inset_ratio)
                    for p in poly_local
                ]
            layers = max(1, math.ceil(abs(z_bottom) / ap))
            _anchor = (cx_p, cy_p)
            if _center_region is not None:
                _arp = _center_region.representative_point()
                _anchor = (float(_arp.x), float(_arp.y))
            _ax, _ay = _anchor

            # 用刀具半径得到刀心允许区域 P⊖r；按 ≤吃刀量(ae) 逐圈向内侵蚀直到为空。
            # 每层的所有 Polygon 分量与内环都要输出（不能只取最大一块/只取外环，否则会大面积漏切）。
            _ring_levels: list[list[list[tuple[float, float]]]] = []
            if _center_region is not None:
                _cur_geom = _center_region
                # 步距 ≤ 吃刀量 ae，且 ≤ 刀半径（0.5d），保证相邻两圈扫掠重叠，不留环间残带
                _ring_step = max(0.4, min(float(ae), d * 0.5))
                for _ in range(300):
                    if _cur_geom.is_empty:
                        break
                    _glist = list(_cur_geom.geoms) if hasattr(_cur_geom, "geoms") else [_cur_geom]
                    _lvl_rings: list[list[tuple[float, float]]] = []
                    for _pg in _glist:
                        if _pg.geom_type != "Polygon" or _pg.is_empty:
                            continue
                        _ext = [(float(x), float(y)) for x, y in list(_pg.exterior.coords)[:-1]]
                        if len(_ext) >= 3:
                            _lvl_rings.append(_ext)
                        for _intr in _pg.interiors:
                            _ic = [(float(x), float(y)) for x, y in list(_intr.coords)[:-1]]
                            if len(_ic) >= 3:
                                _lvl_rings.append(_ic)
                    if _lvl_rings:
                        _ring_levels.append(_lvl_rings)
                    _cur_geom = _cur_geom.buffer(-_ring_step, join_style="round", quad_segs=round_quad_segs(_ring_step))
            else:
                _ring_levels = [[[(float(x), float(y)) for x, y in outer_poly]]]

            add_seg("rapid", (start_xy[0], start_xy[1], safe_z), (_ax, _ay, safe_z))
            add_seg("rapid", (_ax, _ay, safe_z), (_ax, _ay, 2.0))

            _anchor_clr = 0.0
            if _center_region is not None:
                _anchor_clr = float(_center_region.boundary.distance(ShapelyPoint(_ax, _ay)))

            for li in range(1, layers + 1):
                z = max(z_bottom, -li * ap)
                z_prev = 0.3 if li == 1 else max(z_bottom, -(li - 1) * ap)
                if _anchor_clr > 0.15:
                    ramp_r = min(max(0.4, _anchor_clr * 0.5), max(0.5, d * 0.35))
                else:
                    ramp_r = min(max(0.4, (min_rad - tool_r) * 0.35), max(0.5, d * 0.35))
                if op.ramp_angle_deg is not None and op.ramp_angle_deg > 0:
                    _ang = math.radians(max(0.5, min(45.0, float(op.ramp_angle_deg))))
                    _want_r = abs(z_prev - z) / (2.0 * math.pi * math.tan(_ang))
                    ramp_r = max(0.3, min(max(0.5, max(0.5, _anchor_clr) * 0.85), _want_r))
                if _anchor_clr > 0.15:
                    ramp_r = min(ramp_r, max(0.15, _anchor_clr * 0.8))
                if li == 1:
                    add_seg("plunge", (_ax, _ay, 2.0), (_ax, _ay, z_prev), feed=max(op.feed_z * 2, 240))
                else:
                    add_seg("rapid", (_ax, _ay, safe_z), (_ax, _ay, z_prev + 0.6))
                add_seg("plunge", (_ax, _ay, z_prev), (_ax + ramp_r, _ay, z_prev))
                if use_arcs:
                    emit_full_circle(_ax, _ay, ramp_r, z_prev, z, ccw=ccw_inner, feed=feed_ramp, pass_role="ramp")
                else:
                    prev_h = (_ax + ramp_r, _ay, z_prev)
                    dsign = 1.0 if ccw_inner else -1.0
                    for s in range(1, 25):
                        t = s / 24.0
                        ang = dsign * 2.0 * math.pi * t
                        nxt_h = (_ax + ramp_r * math.cos(ang), _ay + ramp_r * math.sin(ang), z_prev + (z - z_prev) * t)
                        add_seg("helix", prev_h, nxt_h, feed=feed_ramp, pass_role="ramp")
                        prev_h = nxt_h

                cur_xy = (_ax + ramp_r, _ay)
                cur_z = z
                # 从最内圈往外走：每圈之间抬刀走安全高度，避免横向连接线横穿未切区。
                for _lvi, _level in enumerate(reversed(_ring_levels)):
                    is_outer = _lvi == len(_ring_levels) - 1
                    is_fin = is_outer and li == layers
                    r_feed = feed_finish if is_fin else feed_rough
                    r_role = "finish" if is_fin else "rough"
                    for ring_pts in _level:
                        if len(ring_pts) < 3:
                            continue
                        _sx, _sy = ring_pts[0]
                        add_seg("rapid", (cur_xy[0], cur_xy[1], cur_z), (_sx, _sy, safe_z))
                        add_seg("rapid", (_sx, _sy, safe_z), (_sx, _sy, 2.0))
                        add_seg("plunge", (_sx, _sy, 2.0), (_sx, _sy, z), feed=op.feed_z, pass_role="lead_in")
                        for pi in range(len(ring_pts)):
                            p1 = ring_pts[pi]
                            p2 = ring_pts[(pi + 1) % len(ring_pts)]
                            add_seg("cut", (p1[0], p1[1], z), (p2[0], p2[1], z), feed=r_feed, pass_role=r_role)
                        cur_xy = (_sx, _sy)
                        add_seg("rapid", (_sx, _sy, z), (_sx, _sy, safe_z))
                        cur_z = safe_z
                add_seg("rapid", (cur_xy[0], cur_xy[1], cur_z), (_ax, _ay, safe_z))

            # 覆盖自检（按刀半径扫掠）：若仍有残料，自动补点（圆刀半径覆盖）清掉，避免任何“漏一小块”
            if HAS_SHAPELY and segs:
                try:
                    from shapely.geometry import LineString as _LineString
                    from shapely.ops import unary_union as _unary_union

                    def _sweep_cover() -> object:
                        _ls = []
                        _seen = set()  # 各 Z 层刀路 XY 通常相同 → 去重后 union 从 20k+ 段降到几百段
                        for _sg in segs:
                            if _sg.kind in ("cut", "plunge", "helix"):
                                _key = (_sg.kind, _sg.x1, _sg.y1, _sg.x2, _sg.y2)
                                if _key in _seen:
                                    continue
                                _seen.add(_key)
                                _ls.append(_LineString([(_sg.x1, _sg.y1), (_sg.x2, _sg.y2)]))
                            elif _sg.kind in ("arc_ccw", "arc_cw"):
                                _key = (_sg.kind, _sg.x1, _sg.y1, _sg.x2, _sg.y2, _sg.i or 0.0, _sg.j or 0.0)
                                if _key in _seen:
                                    continue
                                _seen.add(_key)
                                _cx = _sg.x1 + (_sg.i or 0.0)
                                _cy = _sg.y1 + (_sg.j or 0.0)
                                _a1 = math.atan2(_sg.y1 - _cy, _sg.x1 - _cx)
                                _a2 = math.atan2(_sg.y2 - _cy, _sg.x2 - _cx)
                                if _sg.kind == "arc_ccw":
                                    while _a2 < _a1:
                                        _a2 += 2.0 * math.pi
                                else:
                                    while _a2 > _a1:
                                        _a2 -= 2.0 * math.pi
                                _rr = math.hypot(_sg.x1 - _cx, _sg.y1 - _cy)
                                _ls.append(_LineString([
                                    (_cx + _rr * math.cos(_a1 + (_a2 - _a1) * k / 24.0),
                                     _cy + _rr * math.sin(_a1 + (_a2 - _a1) * k / 24.0)) for k in range(25)
                                ]))
                        if not _ls:
                            return None
                        return _unary_union(_ls).buffer(tool_r)

                    _cov = _sweep_cover()
                    if _cov is not None:
                        _left_geom = _pp.difference(_cov)
                        _thr = max(0.25, _pp.area * 0.002)
                        for _round in range(4):
                            if _left_geom.is_empty or _left_geom.area <= _thr:
                                break
                            _parts = list(_left_geom.geoms) if hasattr(_left_geom, "geoms") else [_left_geom]
                            _pts: list[tuple[float, float]] = []
                            for _pg2 in _parts:
                                if _pg2.geom_type != "Polygon" or _pg2.area <= 0.02:
                                    continue
                                _rp2 = _pg2.representative_point()
                                _pts.append((float(_rp2.x), float(_rp2.y)))
                            if not _pts:
                                break
                            _zs = [max(z_bottom, -li2 * ap) for li2 in range(1, layers + 1)]
                            _last = (_ax, _ay, safe_z)
                            for _cxp, _cyp in _pts:
                                for _zc in _zs:
                                    add_seg("rapid", _last, (_cxp, _cyp, safe_z))
                                    add_seg("rapid", (_cxp, _cyp, safe_z), (_cxp, _cyp, 2.0))
                                    add_seg("plunge", (_cxp, _cyp, 2.0), (_cxp, _cyp, _zc), feed=op.feed_z, pass_role="lead_in")
                                    add_seg("rapid", (_cxp, _cyp, _zc), (_cxp, _cyp, safe_z))
                                    _last = (_cxp, _cyp, safe_z)
                            _cover_pts = _unary_union([_cov] + [ShapelyPoint(px2, py2).buffer(tool_r) for px2, py2 in _pts])
                            _left_geom = _pp.difference(_cover_pts)
                except Exception:
                    pass
            return segs


        wall_al = feature.wall_finish_allowance if op.anti_witness_mark else 0.0
        if op.op_type == "slot_mill":
            # 直槽：刀心轨迹只能铺 (槽宽 − 刀径)；原 max(d + 0.4) 的夹取会把窄槽撑大 → 实际切出来比设计宽一圈
            pw = max(0.2, (feature.length or 30.0) - d - wall_al * 2.0)
            ph = max(0.2, (feature.width or 20.0) - d - wall_al * 2.0)
        else:
            pw = max(d + 0.4, (feature.length or 30.0) - d - wall_al * 2.0)
            ph = max(d + 0.4, (feature.width or 20.0) - d - wall_al * 2.0)
        half_w = max(0.2, pw / 2.0)
        half_h = max(0.2, ph / 2.0)
        layers = max(1, math.ceil(abs(z_bottom) / ap))
        add_seg("rapid", (start_xy[0], start_xy[1], safe_z), (fx, fy, safe_z))
        add_seg("rapid", (fx, fy, safe_z), (fx, fy, 2.0))
        for li in range(1, layers + 1):
            z = max(z_bottom, -li * ap)
            z_prev = 2.0 if li == 1 else max(z_bottom, -(li - 1) * ap)
            ramp_r = min(half_w * 0.45, half_h * 0.45, max(0.5, d * 0.35))
            if op.ramp_angle_deg is not None and op.ramp_angle_deg > 0:
                _ang = math.radians(max(0.5, min(45.0, float(op.ramp_angle_deg))))
                _want_r = abs(z_prev - z) / (2.0 * math.pi * math.tan(_ang))
                ramp_r = max(0.3, min(max(0.5, min(half_w, half_h) * 0.9), _want_r))
            if li > 1:
                add_seg("rapid", (fx, fy, safe_z), (fx, fy, z_prev + 1.0))
            add_seg("plunge", (fx, fy, z_prev + (0.5 if li == 1 else 1.0)), (fx + ramp_r, fy, z_prev))
            if use_arcs:
                emit_full_circle(fx, fy, ramp_r, z_prev, z, ccw=ccw_inner, feed=feed_ramp, pass_role="ramp")
                prev = (fx + ramp_r, fy, z)
            else:
                prev = (fx + ramp_r, fy, z_prev)
                dir_sign = 1.0 if ccw_inner else -1.0
                for s in range(1, 9):
                    ang = dir_sign * 2.0 * math.pi * (s / 8.0)
                    zz = z_prev - (z_prev - z) * (s / 8.0)
                    nxt = (fx + ramp_r * math.cos(ang), fy + ramp_r * math.sin(ang), zz)
                    add_seg("helix", prev, nxt, feed=feed_ramp, pass_role="ramp")
                    prev = nxt
            rings = max(1, int(math.ceil(max(half_w, half_h) / ae)))
            for ri in range(1, rings + 1):
                ratio = ri / rings
                rw = half_w * ratio
                rh = half_h * ratio
                # 粗切环的角半径必须与最终精修轮廓一致（扣刀半径后）：
                # 以前用固定 rc（~0.3d）给粗切环导圆角，而最后精修按实际 corner_radius 走；
                # 两者不一致时，最后一步到四角会突然按矩形补切一大块（卡刀/吃刀突增）。
                _fin_w = max(0.3, ((feature.length or 30.0) - d) / 2.0)
                _fin_h = max(0.3, ((feature.width or 20.0) - d) / 2.0)
                _r_corner_c = max(0.0, min(_fin_w, _fin_h, (feature.corner_radius or 0.0) - r))
                rc = min(rw, rh, max(0.0, _r_corner_c - wall_al) * ratio)
                if use_arcs and rc >= 0.45:
                    if ccw_inner:
                        c1 = (fx - rw + rc, fy - rh, z)
                        c2 = (fx + rw - rc, fy - rh, z)
                        c3 = (fx + rw, fy - rh + rc, z)
                        c4 = (fx + rw, fy + rh - rc, z)
                        c5 = (fx + rw - rc, fy + rh, z)
                        c6 = (fx - rw + rc, fy + rh, z)
                        c7 = (fx - rw, fy + rh - rc, z)
                        c8 = (fx - rw, fy - rh + rc, z)
                        add_seg("cut", prev, c1, feed=feed_lead_in, pass_role="lead_in")
                        add_seg("cut", c1, c2, feed=feed_rough, pass_role="rough")
                        add_seg("arc_ccw", c2, c3, i_off=0.0, j_off=rc, feed=feed_rough, pass_role="rough")
                        add_seg("cut", c3, c4, feed=feed_rough, pass_role="rough")
                        add_seg("arc_ccw", c4, c5, i_off=-rc, j_off=0.0, feed=feed_rough, pass_role="rough")
                        add_seg("cut", c5, c6, feed=feed_rough, pass_role="rough")
                        add_seg("arc_ccw", c6, c7, i_off=0.0, j_off=-rc, feed=feed_rough, pass_role="rough")
                        add_seg("cut", c7, c8, feed=feed_rough, pass_role="rough")
                        add_seg("arc_ccw", c8, c1, i_off=rc, j_off=0.0, feed=feed_rough, pass_role="rough")
                        prev = c1
                    else:
                        c1 = (fx + rw - rc, fy - rh, z)
                        c2 = (fx - rw + rc, fy - rh, z)
                        c3 = (fx - rw, fy - rh + rc, z)
                        c4 = (fx - rw, fy + rh - rc, z)
                        c5 = (fx - rw + rc, fy + rh, z)
                        c6 = (fx + rw - rc, fy + rh, z)
                        c7 = (fx + rw, fy + rh - rc, z)
                        c8 = (fx + rw, fy - rh + rc, z)
                        add_seg("cut", prev, c1, feed=feed_lead_in, pass_role="lead_in")
                        add_seg("cut", c1, c2, feed=feed_rough, pass_role="rough")
                        add_seg("arc_cw", c2, c3, i_off=0.0, j_off=rc, feed=feed_rough, pass_role="rough")
                        add_seg("cut", c3, c4, feed=feed_rough, pass_role="rough")
                        add_seg("arc_cw", c4, c5, i_off=rc, j_off=0.0, feed=feed_rough, pass_role="rough")
                        add_seg("cut", c5, c6, feed=feed_rough, pass_role="rough")
                        add_seg("arc_cw", c6, c7, i_off=0.0, j_off=-rc, feed=feed_rough, pass_role="rough")
                        add_seg("cut", c7, c8, feed=feed_rough, pass_role="rough")
                        add_seg("arc_cw", c8, c1, i_off=-rc, j_off=0.0, feed=feed_rough, pass_role="rough")
                        prev = c1
                else:
                    corners = (
                        [
                            (fx - rw, fy - rh, z),
                            (fx + rw, fy - rh, z),
                            (fx + rw, fy + rh, z),
                            (fx - rw, fy + rh, z),
                            (fx - rw, fy - rh, z),
                        ]
                        if ccw_inner
                        else [
                            (fx - rw, fy - rh, z),
                            (fx - rw, fy + rh, z),
                            (fx + rw, fy + rh, z),
                            (fx + rw, fy - rh, z),
                            (fx - rw, fy - rh, z),
                        ]
                    )
                    add_seg("cut", prev, corners[0], feed=feed_rough, pass_role="rough")
                    for c_idx in range(len(corners) - 1):
                        add_seg("cut", corners[c_idx], corners[c_idx + 1], feed=feed_rough, pass_role="rough")
                    prev = corners[-1]
            add_seg("rapid", prev, (prev[0], prev[1], safe_z))
            if li < layers:
                add_seg("rapid", (prev[0], prev[1], safe_z), (fx, fy, safe_z))

        # 降接刀纹精加工（四合一）：全刃侧铣 + 90°原生圆弧切入/切出 + 真实内圆角 G02/G03 拐角减速 + 2.5mm切向重叠 + 独立精修进给 + 可选弹簧光刀
        if op.anti_witness_mark:
            fin_w = max(0.3, ((feature.length or 30.0) - d) / 2.0)
            fin_h = max(0.3, ((feature.width or 20.0) - d) / 2.0)
            # 内圆角中心轨迹半径（R_corner - R_tool）：若 > 0.25mm 则输出真实 G03/G02 圆角并自动启用拐角减速 feed_corner！
            r_path = max(0.0, min(fin_w, fin_h, (feature.corner_radius or 0.0) - r))
            arc_r = min(2.5, fin_h * 0.42, fin_w * 0.42)
            passes = 2 if op.spring_pass else 1
            comp_on = comp_dir_code if op.use_cutter_comp else None
            comp_off = "G40" if op.use_cutter_comp else None
            arc_kind = "arc_ccw" if ccw_inner else "arc_cw"

            for pass_i in range(passes):
                p_feed = feed_spring if pass_i == 1 else feed_finish
                p_corner_feed = feed_spring if pass_i == 1 else feed_corner
                p_role = "spring" if pass_i == 1 else "finish"

                add_seg("rapid", (fx, fy, safe_z), (fx, fy, 2.0))
                add_seg("plunge", (fx, fy, 2.0), (fx, fy, z_bottom))

                wall_entry = (fx, fy - fin_h, z_bottom)
                if ccw_inner:
                    # 逆时针（M03 顺铣内壁 / M04 逆铣内壁）
                    entry_start = (fx - arc_r, fy - fin_h + arc_r, z_bottom)
                    add_seg("cut", (fx, fy, z_bottom), entry_start, comp=comp_on, feed=feed_lead_in, pass_role="lead_in")
                    if use_arcs and arc_r >= 0.4:
                        add_seg("arc_ccw", entry_start, wall_entry, i_off=arc_r, j_off=0.0, feed=feed_lead_in, pass_role="lead_in")
                    else:
                        add_seg("cut", entry_start, wall_entry, feed=feed_lead_in, pass_role="lead_in")

                    if use_arcs and r_path >= 0.25:
                        # 带真实内圆角 G03 + 拐角自动减速的顺滑闭合精修轮廓
                        p1 = (fx + fin_w - r_path, fy - fin_h, z_bottom)
                        p2 = (fx + fin_w, fy - fin_h + r_path, z_bottom)
                        p3 = (fx + fin_w, fy + fin_h - r_path, z_bottom)
                        p4 = (fx + fin_w - r_path, fy + fin_h, z_bottom)
                        p5 = (fx - fin_w + r_path, fy + fin_h, z_bottom)
                        p6 = (fx - fin_w, fy + fin_h - r_path, z_bottom)
                        p7 = (fx - fin_w, fy - fin_h + r_path, z_bottom)
                        p8 = (fx - fin_w + r_path, fy - fin_h, z_bottom)
                        ov_pt = (fx + min(2.5, max(0.3, fin_w - r_path) * 0.5), fy - fin_h, z_bottom)
                        add_seg("cut", wall_entry, p1, feed=p_feed, pass_role=p_role)
                        add_seg(arc_kind, p1, p2, i_off=0.0, j_off=r_path, feed=p_corner_feed, pass_role="corner")
                        add_seg("cut", p2, p3, feed=p_feed, pass_role=p_role)
                        add_seg(arc_kind, p3, p4, i_off=-r_path, j_off=0.0, feed=p_corner_feed, pass_role="corner")
                        add_seg("cut", p4, p5, feed=p_feed, pass_role=p_role)
                        add_seg(arc_kind, p5, p6, i_off=0.0, j_off=-r_path, feed=p_corner_feed, pass_role="corner")
                        add_seg("cut", p6, p7, feed=p_feed, pass_role=p_role)
                        add_seg(arc_kind, p7, p8, i_off=r_path, j_off=0.0, feed=p_corner_feed, pass_role="corner")
                        add_seg("cut", p8, ov_pt, feed=p_feed, pass_role=p_role)
                        prev = ov_pt
                    else:
                        wall_pts = [
                            (fx + fin_w, fy - fin_h, z_bottom),
                            (fx + fin_w, fy + fin_h, z_bottom),
                            (fx - fin_w, fy + fin_h, z_bottom),
                            (fx - fin_w, fy - fin_h, z_bottom),
                            (fx + min(2.5, fin_w * 0.4), fy - fin_h, z_bottom),
                        ]
                        prev = wall_entry
                        for p in wall_pts:
                            add_seg("cut", prev, p, feed=p_feed, pass_role=p_role)
                            prev = p

                    exit_end = (prev[0] + arc_r, prev[1] + arc_r, z_bottom)
                    if use_arcs and arc_r >= 0.4:
                        add_seg("arc_ccw", prev, exit_end, i_off=0.0, j_off=arc_r, feed=feed_lead_in, pass_role="lead_in")
                    else:
                        add_seg("cut", prev, exit_end, feed=feed_lead_in, pass_role="lead_in")
                else:
                    # 顺时针（M03 逆铣内壁 / M04 顺铣内壁）：对称镜像切入、绕行与切出
                    entry_start = (fx + arc_r, fy - fin_h + arc_r, z_bottom)
                    add_seg("cut", (fx, fy, z_bottom), entry_start, comp=comp_on, feed=feed_lead_in, pass_role="lead_in")
                    if use_arcs and arc_r >= 0.4:
                        add_seg("arc_cw", entry_start, wall_entry, i_off=-arc_r, j_off=0.0, feed=feed_lead_in, pass_role="lead_in")
                    else:
                        add_seg("cut", entry_start, wall_entry, feed=feed_lead_in, pass_role="lead_in")

                    if use_arcs and r_path >= 0.25:
                        p1 = (fx - fin_w + r_path, fy - fin_h, z_bottom)
                        p2 = (fx - fin_w, fy - fin_h + r_path, z_bottom)
                        p3 = (fx - fin_w, fy + fin_h - r_path, z_bottom)
                        p4 = (fx - fin_w + r_path, fy + fin_h, z_bottom)
                        p5 = (fx + fin_w - r_path, fy + fin_h, z_bottom)
                        p6 = (fx + fin_w, fy + fin_h - r_path, z_bottom)
                        p7 = (fx + fin_w, fy - fin_h + r_path, z_bottom)
                        p8 = (fx + fin_w - r_path, fy - fin_h, z_bottom)
                        ov_pt = (fx - min(2.5, max(0.3, fin_w - r_path) * 0.5), fy - fin_h, z_bottom)
                        add_seg("cut", wall_entry, p1, feed=p_feed, pass_role=p_role)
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
                        wall_pts = [
                            (fx - fin_w, fy - fin_h, z_bottom),
                            (fx - fin_w, fy + fin_h, z_bottom),
                            (fx + fin_w, fy + fin_h, z_bottom),
                            (fx + fin_w, fy - fin_h, z_bottom),
                            (fx - min(2.5, fin_w * 0.4), fy - fin_h, z_bottom),
                        ]
                        prev = wall_entry
                        for p in wall_pts:
                            add_seg("cut", prev, p, feed=p_feed, pass_role=p_role)
                            prev = p

                    exit_end = (prev[0] - arc_r, prev[1] + arc_r, z_bottom)
                    if use_arcs and arc_r >= 0.4:
                        add_seg("arc_cw", prev, exit_end, i_off=0.0, j_off=arc_r, feed=feed_lead_in, pass_role="lead_in")
                    else:
                        add_seg("cut", prev, exit_end, feed=feed_lead_in, pass_role="lead_in")

                add_seg("cut", exit_end, (fx, fy, z_bottom), comp=comp_off, feed=feed_lead_in, pass_role="lead_in")
                add_seg("rapid", (fx, fy, z_bottom), (fx, fy, safe_z))
        return segs
    return None
