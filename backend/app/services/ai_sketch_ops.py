"""2D 草图 AI 操作执行引擎与几何变换辅助（从 ai_service.py 抽离）。"""
from __future__ import annotations

import math
import re
import time
from typing import Optional

from app.models.schemas import (
    FeatureItem,
    PartModel,
    SketchConstraint,
    SketchEntity,
)
from app.services.ai_geometry_guard import _build_regular_polygon_points, _infer_has_body
from app.services.sketch_solver import solve_sketch_constraints

def _reflect_pt_2d(px: float, py: float, ax: float, ay: float, bx: float, by: float) -> list[float]:
    dx = bx - ax
    dy = by - ay
    length = math.hypot(dx, dy)
    if length < 1e-6:
        return [round(px, 2), round(py, 2)]
    nx = -dy / length
    ny = dx / length
    dist = (px - ax) * nx + (py - ay) * ny
    return [round(px - 2.0 * dist * nx, 2), round(py - 2.0 * dist * ny, 2)]


def _rotate_pt_2d(px: float, py: float, cx: float, cy: float, rad: float) -> list[float]:
    c = math.cos(rad)
    s = math.sin(rad)
    rx = px - cx
    ry = py - cy
    return [round(cx + rx * c - ry * s, 2), round(cy + rx * s + ry * c, 2)]


def _entity_to_cut_feature(ent: SketchEntity, lx: float, ly: float, lz: float, depth: float, through: bool, corner_r: float, fid: str) -> Optional[FeatureItem]:
    if ent.kind in ("centerline", "line"):
        return None
    if ent.kind == "circle" and ent.diameter:
        dep = lz if through else min(lz, max(0.5, depth))
        is_th = through or dep >= lz - 0.2
        return FeatureItem(
            id=fid,
            name=f"AI{'通孔' if is_th else '盲孔'} Ø{ent.diameter:g}×{dep:g}",
            type="hole",
            x=round(ent.cx if ent.cx is not None else lx / 2.0, 2),
            y=round(ent.cy if ent.cy is not None else ly / 2.0, 2),
            diameter=round(ent.diameter, 2),
            depth=round(dep, 2),
            through=is_th,
            hole_strategy="helical_bore" if ent.diameter > 12.0 else "auto",
            notes="由 AI 草图工具自动拉伸切除",
        )
    if ent.kind in ("rect", "slot") and ent.width and ent.height:
        dep = min(lz, max(0.5, depth))
        if ent.kind == "slot":
            sl = max(ent.width, ent.height)
            sw = min(ent.width, ent.height)
            return FeatureItem(
                id=fid,
                name=f"AI直槽 {sl:g}×{sw:g} 深{dep:g}",
                type="slot",
                x=round(ent.cx if ent.cx is not None else lx / 2.0, 2),
                y=round(ent.cy if ent.cy is not None else ly / 2.0, 2),
                length=round(sl, 2),
                width=round(sw, 2),
                depth=round(dep, 2),
                through=dep >= lz - 0.2,
                corner_radius=round(sw / 2.0, 2),
                anti_witness_mark=True,
                notes="由 AI 草图工具自动拉伸切除",
            )
        rc = max(0.0, ent.corner_radius if ent.corner_radius > 0 else corner_r)
        return FeatureItem(
            id=fid,
            name=f"AI型腔 {ent.width:g}×{ent.height:g} 深{dep:g}",
            type="pocket",
            x=round(ent.cx if ent.cx is not None else lx / 2.0, 2),
            y=round(ent.cy if ent.cy is not None else ly / 2.0, 2),
            length=round(ent.width, 2),
            width=round(ent.height, 2),
            depth=round(dep, 2),
            through=dep >= lz - 0.2,
            corner_radius=round(rc, 2),
            anti_witness_mark=True,
            notes="由 AI 草图工具自动拉伸切除",
        )
    if ent.kind == "polygon" and len(ent.points) >= 3:
        xs = [p[0] for p in ent.points]
        ys = [p[1] for p in ent.points]
        dep = min(lz, max(0.5, depth))
        return FeatureItem(
            id=fid,
            name=f"AI多边形型腔 深{dep:g}",
            type="pocket",
            x=round((min(xs) + max(xs)) / 2.0, 2),
            y=round((min(ys) + max(ys)) / 2.0, 2),
            length=round(max(4.0, max(xs) - min(xs)), 2),
            width=round(max(4.0, max(ys) - min(ys)), 2),
            depth=round(dep, 2),
            through=dep >= lz - 0.2,
            corner_radius=round(corner_r, 2),
            polygon_points=ent.points,
            anti_witness_mark=True,
            notes="由 AI 多边形草图拉伸切除",
        )
    return None


def _entity_to_boss_feature(ent: SketchEntity, lx: float, ly: float, height: float, fid: str) -> Optional[FeatureItem]:
    if ent.kind in ("centerline", "line"):
        return None
    h = max(0.5, height)
    if ent.kind == "circle" and ent.diameter:
        return FeatureItem(
            id=fid,
            name=f"AI圆柱凸台 Ø{ent.diameter:g}×高{h:g}",
            type="boss",
            boss_shape="circle",
            x=round(ent.cx if ent.cx is not None else lx / 2.0, 2),
            y=round(ent.cy if ent.cy is not None else ly / 2.0, 2),
            diameter=round(ent.diameter, 2),
            depth=round(h, 2),
            notes="由 AI 草图向上拉伸凸台",
        )
    if ent.kind in ("rect", "slot") and ent.width and ent.height:
        return FeatureItem(
            id=fid,
            name=f"AI矩形凸台 {ent.width:g}×{ent.height:g}×高{h:g}",
            type="boss",
            boss_shape="rect",
            x=round(ent.cx if ent.cx is not None else lx / 2.0, 2),
            y=round(ent.cy if ent.cy is not None else ly / 2.0, 2),
            length=round(ent.width, 2),
            width=round(ent.height, 2),
            depth=round(h, 2),
            corner_radius=round(ent.corner_radius, 2),
            notes="由 AI 草图向上拉伸凸台",
        )
    if ent.kind == "polygon" and len(ent.points) >= 3:
        xs = [p[0] for p in ent.points]
        ys = [p[1] for p in ent.points]
        return FeatureItem(
            id=fid,
            name=f"AI异形凸台 高{h:g}",
            type="boss",
            boss_shape="polygon",
            x=round((min(xs) + max(xs)) / 2.0, 2),
            y=round((min(ys) + max(ys)) / 2.0, 2),
            length=round(max(4.0, max(xs) - min(xs)), 2),
            width=round(max(4.0, max(ys) - min(ys)), 2),
            depth=round(h, 2),
            polygon_points=ent.points,
            notes="由 AI 多边形草图拉伸凸台",
        )
    return None


def _execute_sketch_ops(
    part: PartModel,
    ops: list[dict],
    selected_sketch_ids: list[str],
) -> tuple[PartModel, list[str], bool]:
    """精确 CAD 2D 草图工具执行器：把结构化 sketch_ops 流水线确定性落地为精确几何与 3D 特征。"""
    next_sk = [e.model_copy(deep=True) for e in part.sketch_entities]
    next_ft = [f.model_copy(deep=True) for f in part.features]
    lx, ly, lz = part.length_x, part.width_y, part.thickness_z
    has_body = part.has_body
    has_stock = part.has_stock
    edge_fillet = part.edge_fillet
    edge_chamfer = part.edge_chamfer
    corner_fillets = dict(part.corner_fillets or {})
    edge_chamfers = dict(part.edge_chamfers or {})
    part_shape = part.part_shape
    outline_points = [list(pt) for pt in part.outline_points]
    body_update: dict = {}

    actions: list[str] = []
    did_extrude = False
    last_created_ids: list[str] = []
    ts = int(time.time() * 100) % 100000

    def next_uid(prefix: str) -> str:
        nonlocal ts
        ts += 1
        return f"{prefix}_{ts}"

    def resolve_source_entities(spec: object) -> list[SketchEntity]:
        if isinstance(spec, list) and spec:
            id_set = set(str(x) for x in spec)
            return [e for e in next_sk if e.id in id_set]
        if spec == "last" and last_created_ids:
            id_set = set(last_created_ids)
            return [e for e in next_sk if e.id in id_set]
        if spec == "selected" and selected_sketch_ids:
            id_set = set(selected_sketch_ids)
            return [e for e in next_sk if e.id in id_set]
        if spec == "all":
            return [e for e in next_sk if e.kind not in ("centerline", "line")]
        # 默认优先选用户高亮的图元，其次最近新建的非构造图元
        if selected_sketch_ids:
            picked = [e for e in next_sk if e.id in selected_sketch_ids and e.kind not in ("centerline",)]
            if picked:
                return picked
        if last_created_ids:
            picked = [e for e in next_sk if e.id in last_created_ids and e.kind not in ("centerline", "line")]
            if picked:
                return picked
        closable = [e for e in next_sk if e.kind not in ("centerline", "line")]
        return closable[-1:] if closable else []

    for raw_op in ops:
        if not isinstance(raw_op, dict):
            continue
        op_name = str(raw_op.get("op") or raw_op.get("tool") or "").strip().lower()

        if op_name == "add_centerlines":
            mode = str(raw_op.get("mode", "cross"))
            added_cl: list[str] = []
            if mode in ("cross", "vertical"):
                xv = round(float(raw_op.get("x", lx / 2.0)), 2)
                eid = next_uid("sk_cl_v")
                next_sk.append(SketchEntity(id=eid, kind="centerline", construction=True, x1=xv, y1=-6.0, x2=xv, y2=round(ly + 6.0, 2), label=f"竖直中心线 X={xv:g}"))
                added_cl.append(eid)
            if mode in ("cross", "horizontal"):
                yh = round(float(raw_op.get("y", ly / 2.0)), 2)
                eid = next_uid("sk_cl_h")
                next_sk.append(SketchEntity(id=eid, kind="centerline", construction=True, x1=-6.0, y1=yh, x2=round(lx + 6.0, 2), y2=yh, label=f"水平中心线 Y={yh:g}"))
                added_cl.append(eid)
            if mode == "custom" and raw_op.get("x1") is not None:
                eid = next_uid("sk_cl_c")
                next_sk.append(SketchEntity(
                    id=eid, kind="centerline", construction=True,
                    x1=float(raw_op["x1"]), y1=float(raw_op["y1"]),
                    x2=float(raw_op["x2"]), y2=float(raw_op["y2"]),
                    label=str(raw_op.get("label") or "自定义中心线"),
                ))
                added_cl.append(eid)
            if added_cl:
                last_created_ids = added_cl
                actions.append("添加中心线（构造参考线）")

        elif op_name == "add_line":
            x1 = float(raw_op.get("x1", 0))
            y1 = float(raw_op.get("y1", 0))
            x2 = float(raw_op.get("x2", lx))
            y2 = float(raw_op.get("y2", ly))
            is_cl = bool(raw_op.get("construction", False))
            eid = next_uid("sk_ln")
            next_sk.append(SketchEntity(
                id=eid, kind="centerline" if is_cl else "line", construction=is_cl,
                x1=round(x1, 2), y1=round(y1, 2), x2=round(x2, 2), y2=round(y2, 2),
                label=str(raw_op.get("label") or f"直线 L={round(math.hypot(x2 - x1, y2 - y1), 1)}"),
            ))
            last_created_ids = [eid]
            actions.append(f"绘制直线 ({x1:g},{y1:g})→({x2:g},{y2:g})")

        elif op_name == "add_rect":
            w = max(2.0, float(raw_op.get("width", 40.0)))
            h = max(2.0, float(raw_op.get("height", 30.0)))
            cx = float(raw_op.get("cx", lx / 2.0))
            cy = float(raw_op.get("cy", ly / 2.0))
            rc = max(0.0, float(raw_op.get("corner_radius", 0.0)))
            eid = next_uid("sk_rect")
            next_sk.append(SketchEntity(
                id=eid, kind="rect", cx=round(cx, 2), cy=round(cy, 2),
                width=round(w, 2), height=round(h, 2), corner_radius=round(rc, 2),
                label=f"矩形 {w:g}×{h:g}" + (f" R{rc:g}" if rc > 0 else ""),
            ))
            last_created_ids = [eid]
            actions.append(f"绘制矩形 {w:g}×{h:g}mm")

        elif op_name == "add_circle":
            d = max(1.0, float(raw_op.get("diameter", 10.0)))
            cx = float(raw_op.get("cx", lx / 2.0))
            cy = float(raw_op.get("cy", ly / 2.0))
            eid = next_uid("sk_cir")
            next_sk.append(SketchEntity(
                id=eid, kind="circle", cx=round(cx, 2), cy=round(cy, 2), diameter=round(d, 2),
                label=f"圆 Ø{d:g}",
            ))
            last_created_ids = [eid]
            actions.append(f"绘制圆 Ø{d:g}mm @({cx:g},{cy:g})")

        elif op_name == "add_slot":
            w = max(4.0, float(raw_op.get("width", raw_op.get("length", 40.0))))
            h = max(2.0, float(raw_op.get("height", 10.0)))
            cx = float(raw_op.get("cx", lx / 2.0))
            cy = float(raw_op.get("cy", ly / 2.0))
            eid = next_uid("sk_slot")
            next_sk.append(SketchEntity(
                id=eid, kind="slot", cx=round(cx, 2), cy=round(cy, 2),
                width=round(w, 2), height=round(h, 2), corner_radius=round(min(w, h) / 2.0, 2),
                label=f"直槽 {w:g}×{h:g}",
            ))
            last_created_ids = [eid]
            actions.append(f"绘制直槽 {w:g}×{h:g}mm")

        elif op_name == "add_regular_polygon":
            sides = max(3, min(24, int(raw_op.get("sides", 6))))
            rad = max(2.0, float(raw_op.get("radius", 12.0)))
            cx = float(raw_op.get("cx", lx / 2.0))
            cy = float(raw_op.get("cy", ly / 2.0))
            rot = float(raw_op.get("rotation_deg", 0.0))
            pts = [
                [round(cx + math.cos(math.radians(rot) + i * 2 * math.pi / sides) * rad, 2),
                 round(cy + math.sin(math.radians(rot) + i * 2 * math.pi / sides) * rad, 2)]
                for i in range(sides)
            ]
            eid = next_uid("sk_rpoly")
            next_sk.append(SketchEntity(id=eid, kind="polygon", points=pts, label=f"正{sides}边形 R{rad:g}"))
            last_created_ids = [eid]
            actions.append(f"绘制正{sides}边形 (外接半径 {rad:g}mm)")

        elif op_name == "add_polygon":
            pts = [
                [round(float(p[0]), 2), round(float(p[1]), 2)]
                for p in (raw_op.get("points") or [])
                if isinstance(p, (list, tuple)) and len(p) >= 2
            ]
            if len(pts) >= 3:
                eid = next_uid("sk_poly")
                next_sk.append(SketchEntity(id=eid, kind="polygon", points=pts, label=f"多边形 ({len(pts)}点)"))
                last_created_ids = [eid]
                actions.append(f"绘制 {len(pts)} 点多边形")

        elif op_name == "mirror":
            srcs = resolve_source_entities(raw_op.get("source_ids"))
            axis_spec = str(raw_op.get("axis", "vertical_center"))
            ax, ay, bx, by = lx / 2.0, 0.0, lx / 2.0, ly
            axis_label = f"竖直中心线 X={lx / 2.0:g}"
            if axis_spec == "horizontal_center":
                ax, ay, bx, by = 0.0, ly / 2.0, lx, ly / 2.0
                axis_label = f"水平中心线 Y={ly / 2.0:g}"
            elif axis_spec == "custom" and raw_op.get("x1") is not None:
                ax, ay = float(raw_op["x1"]), float(raw_op["y1"])
                bx, by = float(raw_op["x2"]), float(raw_op["y2"])
                axis_label = "指定对称轴"
            elif axis_spec not in ("vertical_center", "horizontal_center"):
                cl_match = next(
                    (e for e in next_sk if e.id == axis_spec and e.x1 is not None and e.x2 is not None),
                    None,
                )
                if cl_match:
                    ax, ay, bx, by = cl_match.x1, cl_match.y1 or 0.0, cl_match.x2, cl_match.y2 or 0.0
                    axis_label = cl_match.label or "中心线"

            mir_ids: list[str] = []
            for ent in srcs:
                copy = ent.model_copy(deep=True)
                copy.id = next_uid("sk_mir")
                copy.linked_feature_id = None
                copy.label = f"{ent.label or ent.kind} (镜像)"
                if ent.kind in ("line", "centerline") and ent.x1 is not None and ent.x2 is not None:
                    p1 = _reflect_pt_2d(ent.x1, ent.y1 or 0.0, ax, ay, bx, by)
                    p2 = _reflect_pt_2d(ent.x2, ent.y2 or 0.0, ax, ay, bx, by)
                    copy.x1, copy.y1 = p1[0], p1[1]
                    copy.x2, copy.y2 = p2[0], p2[1]
                elif ent.kind == "polygon" and ent.points:
                    copy.points = [_reflect_pt_2d(p[0], p[1], ax, ay, bx, by) for p in ent.points]
                elif ent.cx is not None and ent.cy is not None:
                    rp = _reflect_pt_2d(ent.cx, ent.cy, ax, ay, bx, by)
                    copy.cx, copy.cy = rp[0], rp[1]
                next_sk.append(copy)
                mir_ids.append(copy.id)
            if mir_ids:
                last_created_ids = [e.id for e in srcs] + mir_ids
                actions.append(f"沿{axis_label}镜像生成 {len(mir_ids)} 个对称图元")

        elif op_name == "rect_pattern":
            nx = max(1, min(12, int(raw_op.get("nx", 2))))
            ny = max(1, min(12, int(raw_op.get("ny", 2))))
            dx = float(raw_op.get("dx", 40.0))
            dy = float(raw_op.get("dy", 30.0))
            pat_ids: list[str] = []

            if raw_op.get("diameter") is not None or not resolve_source_entities(raw_op.get("source_ids")):
                # 直接从参数按零件中心居中布阵
                d_val = float(raw_op.get("diameter", 10.0))
                cx0 = float(raw_op.get("cx", lx / 2.0))
                cy0 = float(raw_op.get("cy", ly / 2.0))
                x_off0 = cx0 - ((nx - 1) * dx) / 2.0
                y_off0 = cy0 - ((ny - 1) * dy) / 2.0
                for ix in range(nx):
                    for iy in range(ny):
                        eid = next_uid("sk_rp")
                        next_sk.append(SketchEntity(
                            id=eid, kind="circle",
                            cx=round(x_off0 + ix * dx, 2), cy=round(y_off0 + iy * dy, 2),
                            diameter=round(d_val, 2), label=f"阵列圆 Ø{d_val:g}",
                        ))
                        pat_ids.append(eid)
            else:
                srcs = resolve_source_entities(raw_op.get("source_ids"))
                sym = bool(raw_op.get("symmetric", False))
                xs0 = -((nx - 1) // 2) if sym else 0
                ys0 = -((ny - 1) // 2) if sym else 0
                for ix in range(nx):
                    for iy in range(ny):
                        kx, ky = xs0 + ix, ys0 + iy
                        if kx == 0 and ky == 0:
                            continue
                        for ent in srcs:
                            c = ent.model_copy(deep=True)
                            c.id = next_uid("sk_rp")
                            c.linked_feature_id = None
                            if c.cx is not None and c.cy is not None:
                                c.cx = round(c.cx + kx * dx, 2)
                                c.cy = round(c.cy + ky * dy, 2)
                            elif c.x1 is not None and c.x2 is not None:
                                c.x1 = round(c.x1 + kx * dx, 2)
                                c.y1 = round((c.y1 or 0) + ky * dy, 2)
                                c.x2 = round(c.x2 + kx * dx, 2)
                                c.y2 = round((c.y2 or 0) + ky * dy, 2)
                            elif c.points:
                                c.points = [[round(p[0] + kx * dx, 2), round(p[1] + ky * dy, 2)] for p in c.points]
                            next_sk.append(c)
                            pat_ids.append(c.id)
            if pat_ids:
                last_created_ids = pat_ids
                actions.append(f"生成 {nx}×{ny} 矩形阵列（间距 {dx:g}×{dy:g}mm）")

        elif op_name == "circular_pattern":
            count = max(2, min(24, int(raw_op.get("count", 6))))
            cx = float(raw_op.get("cx", lx / 2.0))
            cy = float(raw_op.get("cy", ly / 2.0))
            total_deg = float(raw_op.get("total_angle_deg", 360.0))
            step_deg = (360.0 / count) if abs(total_deg - 360.0) < 0.5 else (total_deg / max(1, count - 1))
            start_deg = float(raw_op.get("start_angle_deg", 0.0))
            cpat_ids: list[str] = []

            if raw_op.get("pcd") is not None or raw_op.get("diameter") is not None:
                pcd = float(raw_op.get("pcd", min(lx, ly) * 0.65))
                d_val = float(raw_op.get("diameter", 8.0))
                rad_pcd = pcd / 2.0
                for k in range(count):
                    a = math.radians(start_deg + k * step_deg)
                    eid = next_uid("sk_cp")
                    next_sk.append(SketchEntity(
                        id=eid, kind="circle",
                        cx=round(cx + math.cos(a) * rad_pcd, 2),
                        cy=round(cy + math.sin(a) * rad_pcd, 2),
                        diameter=round(d_val, 2),
                        label=f"法兰孔#{k+1} Ø{d_val:g}",
                    ))
                    cpat_ids.append(eid)
                actions.append(f"围绕 ({cx:g},{cy:g}) 在分度圆 Ø{pcd:g} 上生成 {count} 个 Ø{d_val:g} 均布圆")
            else:
                srcs = resolve_source_entities(raw_op.get("source_ids"))
                if srcs:
                    cpat_ids.extend(e.id for e in srcs)
                    for k in range(1, count):
                        rad = math.radians(k * step_deg)
                        for ent in srcs:
                            c = ent.model_copy(deep=True)
                            c.id = next_uid("sk_cp")
                            c.linked_feature_id = None
                            if c.cx is not None and c.cy is not None:
                                rp = _rotate_pt_2d(c.cx, c.cy, cx, cy, rad)
                                c.cx, c.cy = rp[0], rp[1]
                            elif c.x1 is not None and c.x2 is not None:
                                p1 = _rotate_pt_2d(c.x1, c.y1 or 0.0, cx, cy, rad)
                                p2 = _rotate_pt_2d(c.x2, c.y2 or 0.0, cx, cy, rad)
                                c.x1, c.y1, c.x2, c.y2 = p1[0], p1[1], p2[0], p2[1]
                            elif c.points:
                                c.points = [_rotate_pt_2d(p[0], p[1], cx, cy, rad) for p in c.points]
                            next_sk.append(c)
                            cpat_ids.append(c.id)
                    actions.append(f"围绕 ({cx:g},{cy:g}) 生成 {count} 份圆形均布阵列")
            if cpat_ids:
                last_created_ids = cpat_ids

        elif op_name == "offset":
            dist = float(raw_op.get("distance", -8.0))
            target = str(raw_op.get("target", "selected"))
            off_ids: list[str] = []
            if target == "outer_boundary" or not resolve_source_entities(raw_op.get("source_ids")):
                nw = max(4.0, round(lx + dist * 2.0, 2))
                nh = max(4.0, round(ly + dist * 2.0, 2))
                nr = max(0.0, round((edge_fillet or 4.0) + dist, 2)) if edge_fillet > 0 else float(raw_op.get("corner_radius", 4.0))
                eid = next_uid("sk_off")
                next_sk.append(SketchEntity(
                    id=eid, kind="rect", cx=round(lx / 2.0, 2), cy=round(ly / 2.0, 2),
                    width=nw, height=nh, corner_radius=round(nr, 2),
                    label=f"外框偏移 {dist:+g} ({nw:g}×{nh:g})",
                ))
                off_ids.append(eid)
            else:
                for ent in resolve_source_entities(raw_op.get("source_ids")):
                    if ent.kind == "circle" and ent.diameter and ent.diameter + dist * 2 > 1:
                        eid = next_uid("sk_off")
                        nd = round(ent.diameter + dist * 2, 2)
                        next_sk.append(ent.model_copy(update={"id": eid, "diameter": nd, "linked_feature_id": None, "label": f"偏移圆 Ø{nd:g}"}))
                        off_ids.append(eid)
                    elif ent.kind in ("rect", "slot") and ent.width and ent.height:
                        nw = round(ent.width + dist * 2, 2)
                        nh = round(ent.height + dist * 2, 2)
                        if nw >= 2 and nh >= 2:
                            eid = next_uid("sk_off")
                            next_sk.append(ent.model_copy(update={"id": eid, "width": nw, "height": nh, "linked_feature_id": None, "label": f"偏移 {nw:g}×{nh:g}"}))
                            off_ids.append(eid)
            if off_ids:
                last_created_ids = off_ids
                actions.append(f"完成等距偏移 {dist:+g}mm")

        elif op_name in ("move", "rotate"):
            dx = float(raw_op.get("dx", 0.0))
            dy = float(raw_op.get("dy", 0.0))
            ang = float(raw_op.get("angle_deg", 0.0))
            cx = float(raw_op.get("cx", lx / 2.0))
            cy = float(raw_op.get("cy", ly / 2.0))
            rad = math.radians(ang)
            copy_flag = bool(raw_op.get("copy", False))
            srcs = resolve_source_entities(raw_op.get("source_ids"))
            xf_ids: list[str] = []
            for ent in srcs:
                t = ent.model_copy(deep=True)
                if copy_flag:
                    t.id = next_uid("sk_xf")
                    t.linked_feature_id = None
                if t.cx is not None and t.cy is not None:
                    rx, ry = _rotate_pt_2d(t.cx, t.cy, cx, cy, rad) if abs(rad) > 1e-5 else [t.cx, t.cy]
                    t.cx, t.cy = round(rx + dx, 2), round(ry + dy, 2)
                elif t.x1 is not None and t.x2 is not None:
                    p1 = _rotate_pt_2d(t.x1, t.y1 or 0.0, cx, cy, rad) if abs(rad) > 1e-5 else [t.x1, t.y1 or 0.0]
                    p2 = _rotate_pt_2d(t.x2, t.y2 or 0.0, cx, cy, rad) if abs(rad) > 1e-5 else [t.x2, t.y2 or 0.0]
                    t.x1, t.y1 = round(p1[0] + dx, 2), round(p1[1] + dy, 2)
                    t.x2, t.y2 = round(p2[0] + dx, 2), round(p2[1] + dy, 2)
                elif t.points:
                    pts_r = [_rotate_pt_2d(p[0], p[1], cx, cy, rad) if abs(rad) > 1e-5 else p for p in t.points]
                    t.points = [[round(p[0] + dx, 2), round(p[1] + dy, 2)] for p in pts_r]
                if copy_flag:
                    next_sk.append(t)
                else:
                    next_sk = [t if x.id == t.id else x for x in next_sk]
                xf_ids.append(t.id)
            if xf_ids:
                last_created_ids = xf_ids
                actions.append(f"{'复制并' if copy_flag else ''}平移({dx:+g},{dy:+g}) / 旋转 {ang:g}°")

        elif op_name == "extrude_cut":
            depth = float(raw_op.get("depth", 8.0))
            through = bool(raw_op.get("through", False))
            cr = float(raw_op.get("corner_radius", 4.0))
            # 默认拉伸最近创建的一批（或所有未关联特征的）闭合图元
            spec = raw_op.get("source_ids")
            if spec is None:
                targets = (
                    [e for e in next_sk if e.id in last_created_ids and e.kind not in ("centerline", "line")]
                    if last_created_ids
                    else [e for e in next_sk if e.kind not in ("centerline", "line") and not e.linked_feature_id]
                )
            else:
                targets = resolve_source_entities(spec)
            cnt = 0
            for ent in targets:
                fid = next_uid("f_sk_ai")
                feat = _entity_to_cut_feature(ent, lx, ly, lz, depth, through, cr, fid)
                if feat:
                    next_ft.append(feat)
                    ent.linked_feature_id = fid
                    cnt += 1
            if cnt > 0:
                has_body = True
                did_extrude = True
                actions.append(f"已将 {cnt} 个草图图元批量拉伸切除为 3D 加工特征")

        elif op_name == "extrude_boss":
            height = max(0.5, float(raw_op.get("height", raw_op.get("depth", 5.0))))
            targets = resolve_source_entities(raw_op.get("source_ids"))
            cnt = 0
            for ent in targets:
                fid = next_uid("f_boss_ai")
                feat = _entity_to_boss_feature(ent, lx, ly, height, fid)
                if feat:
                    next_ft.append(feat)
                    ent.linked_feature_id = fid
                    cnt += 1
            if cnt > 0:
                has_body = True
                did_extrude = True
                actions.append(f"已将 {cnt} 个草图图元拉伸凸台 (高 {height:g}mm)")

        elif op_name == "extrude_body":
            thick = max(2.0, float(raw_op.get("thickness", lz)))
            targets = resolve_source_entities(raw_op.get("source_ids"))
            if targets:
                t0 = targets[0]
                _body_done = False
                if t0.kind in ("rect", "slot") and t0.width and t0.height:
                    lx, ly, lz = max(10.0, t0.width), max(10.0, t0.height), thick
                    edge_fillet = t0.corner_radius
                    part_shape, outline_points = "rectangular", []
                    body_update = {"part_shape": "rectangular", "outline_points": [], "stock_shape": "rectangular", "stock_diameter": None}
                    _body_done = True
                elif t0.kind == "circle" and t0.diameter:
                    # 清空后空白草图：圆 → 圆形零件本体；之前只认 rect/slot，导致 has_body 仍是 false、3D 空坐标系
                    d = max(10.0, float(t0.diameter))
                    lx, ly, lz = d, d, thick
                    edge_fillet = 0.0
                    part_shape, outline_points = "circular", []
                    body_update = {
                        "part_shape": "circular", "outline_points": [], "stock_shape": "cylindrical",
                        "stock_diameter": d, "stock_x": d, "stock_y": d, "stock_z": lz,
                    }
                    _body_done = True
                elif t0.kind == "polygon" and t0.points and len(t0.points) >= 3:
                    # 任意闭合多边形 → 自由异形本体（平移到左下角为 (0,0)，保持原轮廓）
                    xs = [float(p[0]) for p in t0.points]
                    ys = [float(p[1]) for p in t0.points]
                    min_x, min_y = min(xs), min(ys)
                    lx = max(5.0, round(max(xs) - min_x, 2))
                    ly = max(5.0, round(max(ys) - min_y, 2))
                    lz = thick
                    edge_fillet = 0.0
                    part_shape = "freeform"
                    outline_points = [[round(float(p[0]) - min_x, 2), round(float(p[1]) - min_y, 2)] for p in t0.points]
                    body_update = {"part_shape": "freeform", "outline_points": outline_points, "stock_shape": "rectangular", "stock_diameter": None}
                    _body_done = True
                if _body_done:
                    next_sk = [e for e in next_sk if e.id != t0.id]
                    has_body = True
                    has_stock = True
                    did_extrude = True
                    actions.append(f"已将草图拉伸为 3D 实体 {lx:g}×{ly:g}×{lz:g}mm 及 CNC 毛坯")

        elif op_name == "set_fillet":
            r_val = max(0.0, min(min(lx, ly) * 0.35, float(raw_op.get("radius", 4.0))))
            corners = raw_op.get("corners")
            if isinstance(corners, list) and corners:
                for ck in corners:
                    if ck in ("fl", "fr", "br", "bl"):
                        corner_fillets[ck] = r_val
                actions.append(f"已对指定棱角倒圆角 R{r_val:g}")
            else:
                edge_fillet = r_val
                corner_fillets = {}
                actions.append(f"已设置零件四角外倒圆 R{r_val:g}")

        elif op_name == "set_chamfer":
            c_val = max(0.0, min(3.5, float(raw_op.get("chamfer", 1.0))))
            edges = raw_op.get("edges")
            if isinstance(edges, list) and edges:
                for ek in edges:
                    if ek in ("top_front", "top_back", "top_left", "top_right"):
                        edge_chamfers[ek] = c_val
            else:
                edge_chamfer = c_val
                edge_chamfers = {}
            if c_val >= 0.2:
                idx_ch = next((i for i, f in enumerate(next_ft) if f.type == "chamfer_edge"), -1)
                ch_f = FeatureItem(
                    id=next_ft[idx_ch].id if idx_ch >= 0 else "f_chamfer_outer",
                    name=f"顶面外边倒斜角 C{c_val:g}",
                    type="chamfer_edge",
                    x=round(lx / 2.0, 2),
                    y=round(ly / 2.0, 2),
                    length=lx,
                    width=ly,
                    depth=c_val,
                    chamfer=c_val,
                )
                if idx_ch >= 0:
                    next_ft[idx_ch] = ch_f
                else:
                    next_ft.append(ch_f)
            actions.append(f"已设置倒斜角 C{c_val:g}（自动联动 T08 90° 倒角刀）")

        elif op_name == "delete":
            targets = resolve_source_entities(raw_op.get("source_ids"))
            if targets:
                del_sk_ids = {t.id for t in targets}
                del_ft_ids = {t.linked_feature_id for t in targets if t.linked_feature_id}
                next_sk = [e for e in next_sk if e.id not in del_sk_ids]
                if del_ft_ids:
                    next_ft = [f for f in next_ft if f.id not in del_ft_ids]
                actions.append(f"已删除 {len(del_sk_ids)} 个草图图元")

    # 补全顶面飞面（若刚生成实体）
    if has_body and not any(f.type == "top_face" for f in next_ft):
        top_al = part.stock_top_allowance if part.stock_top_allowance > 0 else 1.0
        next_ft.insert(
            0,
            FeatureItem(id="f_top", name="顶面飞面找平", type="top_face", x=round(lx / 2.0, 2), y=round(ly / 2.0, 2), length=lx, width=ly, depth=top_al),
        )

    updated = part.model_copy(
        update={
            "has_body": has_body,
            "has_stock": has_stock,
            "length_x": lx,
            "width_y": ly,
            "thickness_z": lz,
            "stock_x": max(part.stock_x, lx + (4.0 if has_stock else 0.0)),
            "stock_y": max(part.stock_y, ly + (4.0 if has_stock else 0.0)),
            "stock_z": max(part.stock_z, lz + (part.stock_top_allowance if has_stock else 0.0)),
            "edge_fillet": edge_fillet,
            "edge_chamfer": edge_chamfer,
            "corner_fillets": corner_fillets,
            "edge_chamfers": edge_chamfers,
            "sketch_entities": next_sk,
            "features": next_ft,
        }
    )
    if body_update:
        updated = updated.model_copy(update=body_update)
    return updated, actions, did_extrude


