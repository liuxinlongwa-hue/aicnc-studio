"""统一建模内核（OpenCASCADE B-Rep）：PartModel → TopoDS_Shape 的唯一入口。

- build_solid(part)       参数化特征（孔/型腔/槽/凸台/倒角/圆角…）→ 精确 B-Rep 实体
- solid_stats(part)       体积 / 表面积 / 包围盒 / 面边数 / 拓扑有效性（BRepCheck）
- tessellate_part(part)   BRepMesh 三角化 → 给前端 3D 显示的顶点 / 法线 / 索引
- 同一实体同时被 STEP 导出（step_parser）复用 → 一份几何，不再两套。
"""
from __future__ import annotations

import hashlib
import json
import math
import threading
from collections import OrderedDict

from app.models.schemas import PartModel

try:
    from OCP.Bnd import Bnd_Box
    from OCP.BRep import BRep_Tool
    from OCP.BRepAlgoAPI import BRepAlgoAPI_Cut, BRepAlgoAPI_Fuse
    from OCP.BRepBndLib import BRepBndLib
    from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeFace, BRepBuilderAPI_MakePolygon
    from OCP.BRepCheck import BRepCheck_Analyzer
    from OCP.BRepFilletAPI import BRepFilletAPI_MakeChamfer, BRepFilletAPI_MakeFillet
    from OCP.BRepGProp import BRepGProp
    from OCP.BRepMesh import BRepMesh_IncrementalMesh
    from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox, BRepPrimAPI_MakeCylinder, BRepPrimAPI_MakePrism
    from OCP.GProp import GProp_GProps
    from OCP.gp import gp_Ax2, gp_Dir, gp_Pnt, gp_Vec
    from OCP.TopAbs import TopAbs_EDGE, TopAbs_FACE, TopAbs_REVERSED, TopAbs_SOLID
    from OCP.TopExp import TopExp_Explorer
    from OCP.TopLoc import TopLoc_Location
    from OCP.TopoDS import TopoDS

    HAS_OCP = True
except Exception:
    HAS_OCP = False


def _ocp_face(shape):
    fn = getattr(TopoDS, "Face", None) or getattr(TopoDS, "Face_s")
    return fn(shape)


def _ocp_add_bbox(shape, bbox):
    fn = getattr(BRepBndLib, "Add", None) or getattr(BRepBndLib, "Add_s")
    return fn(shape, bbox)


def _ocp_bbox_bounds(bbox) -> tuple[float, float, float, float, float, float]:
    pmin = bbox.CornerMin()
    pmax = bbox.CornerMax()
    return (pmin.X(), pmin.Y(), pmin.Z(), pmax.X(), pmax.Y(), pmax.Z())


def _rounded_rect_pts(cx, cy, w, h, r, seg=8):
    """圆角矩形轮廓点（逆时针），用于 OCC 面棱柱。"""
    hw, hh = float(w) / 2.0, float(h) / 2.0
    rr = max(0.01, min(float(r), hw - 0.01, hh - 0.01))
    pts = []
    for ccx, ccy, a0 in (
        (cx + hw - rr, cy + hh - rr, 0.0),
        (cx - hw + rr, cy + hh - rr, math.pi / 2),
        (cx - hw + rr, cy - hh + rr, math.pi),
        (cx + hw - rr, cy - hh + rr, math.pi * 1.5),
    ):
        for i in range(seg + 1):
            ang = a0 + (math.pi / 2.0) * i / seg
            pts.append((ccx + rr * math.cos(ang), ccy + rr * math.sin(ang)))
    return pts

_BUILD_NOTES: dict[str, list[str]] = {}


def build_solid(part: PartModel):
    """PartModel → 精确 TopoDS_Shape（唯一几何真相）。未装 OCP 或构建失败返回 None。"""
    if not HAS_OCP:
        return None
    _notes: list[str] = []
    try:
        # 1. 根据成品形状构造真实非矩形或矩形 3D 实体：X:[0,lx], Y:[0,ly], Z:[-lz,0]
        if part.part_shape == "freeform" and len(part.outline_points) >= 3:
            lz = part.thickness_z
            poly = BRepBuilderAPI_MakePolygon()
            for pt in part.outline_points:
                poly.Add(gp_Pnt(float(pt[0]), float(pt[1]), -lz))
            poly.Close()
            face = BRepBuilderAPI_MakeFace(poly.Wire()).Face()
            solid = BRepPrimAPI_MakePrism(face, gp_Vec(0.0, 0.0, lz)).Shape()
        elif part.part_shape == "circular":
            rad = min(part.length_x, part.width_y) / 2.0
            ax = gp_Ax2(gp_Pnt(part.length_x / 2.0, part.width_y / 2.0, -part.thickness_z), gp_Dir(0.0, 0.0, 1.0))
            solid = BRepPrimAPI_MakeCylinder(ax, rad, part.thickness_z).Shape()
        elif part.part_shape == "l_shaped":
            lx, ly, lz = part.length_x, part.width_y, part.thickness_z
            cx_cut, cy_cut = lx * 0.45, ly * 0.45
            poly = BRepBuilderAPI_MakePolygon()
            for px, py in [
                (0.0, 0.0),
                (lx, 0.0),
                (lx, ly - cy_cut),
                (lx - cx_cut, ly - cy_cut),
                (lx - cx_cut, ly),
                (0.0, ly),
            ]:
                poly.Add(gp_Pnt(px, py, -lz))
            poly.Close()
            face = BRepBuilderAPI_MakeFace(poly.Wire()).Face()
            solid = BRepPrimAPI_MakePrism(face, gp_Vec(0.0, 0.0, lz)).Shape()
        elif part.part_shape == "clamp_profile":
            # 左圆弧抱箍 + 右方形锁紧耳 布尔合并
            rad = part.width_y / 2.0
            ax = gp_Ax2(gp_Pnt(rad, rad, -part.thickness_z), gp_Dir(0.0, 0.0, 1.0))
            cyl_part = BRepPrimAPI_MakeCylinder(ax, rad, part.thickness_z).Shape()
            ear_part = BRepPrimAPI_MakeBox(
                gp_Pnt(rad, 4.0, -part.thickness_z),
                max(10.0, part.length_x - rad),
                max(10.0, part.width_y - 8.0),
                part.thickness_z,
            ).Shape()
            solid = BRepAlgoAPI_Fuse(cyl_part, ear_part).Shape()
        else:
            solid = BRepPrimAPI_MakeBox(
                gp_Pnt(0.0, 0.0, -part.thickness_z),
                part.length_x,
                part.width_y,
                part.thickness_z,
            ).Shape()

        # 2. 逐个布尔合并凸台 & 布尔切除孔洞与型腔/槽
        for f in part.features:
            if not f.enabled:
                continue
            if f.type == "boss" and f.depth > 0.2:
                if f.boss_shape == "circle" and (f.diameter or f.width):
                    rad = (f.diameter or f.width or 20.0) / 2.0
                    ax = gp_Ax2(gp_Pnt(f.x, f.y, -0.2), gp_Dir(0.0, 0.0, 1.0))
                    boss_s = BRepPrimAPI_MakeCylinder(ax, rad, f.depth + 0.2).Shape()
                    solid = BRepAlgoAPI_Fuse(solid, boss_s).Shape()
                elif f.boss_shape == "polygon" and len(f.polygon_points) >= 3:
                    poly = BRepBuilderAPI_MakePolygon()
                    for pt in f.polygon_points:
                        poly.Add(gp_Pnt(float(pt[0]), float(pt[1]), -0.2))
                    poly.Close()
                    b_face = BRepBuilderAPI_MakeFace(poly.Wire()).Face()
                    boss_s = BRepPrimAPI_MakePrism(b_face, gp_Vec(0.0, 0.0, f.depth + 0.2)).Shape()
                    solid = BRepAlgoAPI_Fuse(solid, boss_s).Shape()
                elif f.length and f.width:
                    boss_s = BRepPrimAPI_MakeBox(
                        gp_Pnt(f.x - f.length / 2.0, f.y - f.width / 2.0, -0.2),
                        f.length,
                        f.width,
                        f.depth + 0.2,
                    ).Shape()
                    solid = BRepAlgoAPI_Fuse(solid, boss_s).Shape()
            elif f.type == "hole" and f.diameter and f.diameter > 0.5:
                dep = part.thickness_z + 2.0 if f.through else f.depth
                ax = gp_Ax2(gp_Pnt(f.x, f.y, -dep), gp_Dir(0.0, 0.0, 1.0))
                cyl = BRepPrimAPI_MakeCylinder(ax, f.diameter / 2.0, dep + 1.0).Shape()
                solid = BRepAlgoAPI_Cut(solid, cyl).Shape()
            elif f.type == "loft" and f.loft_sections and len(f.loft_sections) >= 2:
                # 放样特征：多个闭合轮廓按 loft_height 等间距上下排布，BRepOffsetAPI_ThruSections 做放样实体
                try:
                    from OCP.BRepOffsetAPI import BRepOffsetAPI_ThruSections

                    _lsecs = f.loft_sections
                    _lh = float(f.loft_height or 10.0)
                    _ln = len(_lsecs)
                    _lts = BRepOffsetAPI_ThruSections(True, False, 1e-3)
                    _ldir = 1.0 if f.loft_op != "cut" else -1.0
                    for _li, _lpoly in enumerate(_lsecs):
                        _lz = _ldir * _lh * (_li / max(1, _ln - 1))
                        _lpts = [(float(q[0]), float(q[1])) for q in _lpoly]
                        # 统一按逆时针（正面积）方向，避免各截面绕向相反导致放样失败
                        _la = 0.0
                        for _lk in range(len(_lpts)):
                            _la += _lpts[_lk][0] * _lpts[(_lk + 1) % len(_lpts)][1] - _lpts[(_lk + 1) % len(_lpts)][0] * _lpts[_lk][1]
                        if _la < 0:
                            _lpts = list(reversed(_lpts))
                        _lmp = BRepBuilderAPI_MakePolygon()
                        for _lx, _ly in _lpts:
                            _lmp.Add(gp_Pnt(_lx, _ly, _lz))
                        _lmp.Close()
                        _lts.AddWire(_lmp.Wire())
                    _lts.Build()
                    if _lts.IsDone():
                        _lshape = _lts.Shape()
                        if f.loft_op == "cut":
                            solid = BRepAlgoAPI_Cut(solid, _lshape).Shape()
                        else:
                            solid = BRepAlgoAPI_Fuse(solid, _lshape).Shape()
                except Exception:
                    pass
            elif f.type == "sweep" and f.sweep_path and len(f.sweep_path) >= 2 and f.sweep_diameter:
                # 扫掠圆管：沿路径逐段造圆柱 + 节点补球（capsule 拼法）；OCC MakePipeShell 在折角/直线时易产生无效实体
                try:
                    from OCP.BRepPrimAPI import BRepPrimAPI_MakeSphere

                    _spts = [(float(q[0]), float(q[1])) for q in f.sweep_path]
                    _sr = float(f.sweep_diameter) / 2.0
                    _sop = BRepAlgoAPI_Cut if f.sweep_op == "cut" else BRepAlgoAPI_Fuse
                    for _si in range(len(_spts) - 1):
                        _sx1, _sy1 = _spts[_si]
                        _sx2, _sy2 = _spts[_si + 1]
                        _sdx, _sdy = _sx2 - _sx1, _sy2 - _sy1
                        _sl = math.hypot(_sdx, _sdy)
                        if _sl < 1e-6:
                            continue
                        _scyl = BRepPrimAPI_MakeCylinder(
                            gp_Ax2(gp_Pnt(_sx1, _sy1, 0.0), gp_Dir(_sdx, _sdy, 0.0)), _sr, _sl
                        ).Shape()
                        solid = _sop(solid, _scyl).Shape()
                    for _sx, _sy in _spts:
                        _ssph = BRepPrimAPI_MakeSphere(gp_Pnt(_sx, _sy, 0.0), _sr).Shape()
                        solid = _sop(solid, _ssph).Shape()
                except Exception:
                    pass
            elif f.type == "revolve" and f.polygon_points and len(f.polygon_points) >= 3:
                # 旋转特征：2D 剖面 polygon_points（XY 平面）绕一条在 XY 平面里的轴旋转 360°
                try:
                    from OCP.BRepPrimAPI import BRepPrimAPI_MakeRevol
                    from OCP.gp import gp_Ax1

                    _rdir = "x" if f.revolve_axis == "x" else "y"
                    _rpos = float(f.revolve_axis_pos) if f.revolve_axis_pos is not None else None
                    if _rpos is not None:
                        _rp = [(float(q[0]), float(q[1])) for q in f.polygon_points]
                        _sides = []
                        for _qx, _qy in _rp:
                            _sides.append((_qx - _rpos) if _rdir == "y" else (_qy - _rpos))
                        _pos = any(v > 1e-6 for v in _sides)
                        _neg = any(v < -1e-6 for v in _sides)
                        if _pos and _neg:
                            raise ValueError("剖面跨过旋转轴")
                        if not _pos and not _neg:
                            raise ValueError("剖面全部在旋转轴上")
                        _axo = gp_Pnt(_rpos, 0.0, 0.0) if _rdir == "y" else gp_Pnt(0.0, _rpos, 0.0)
                        _axd = gp_Dir(0.0, 1.0, 0.0) if _rdir == "y" else gp_Dir(1.0, 0.0, 0.0)
                        _poly = BRepBuilderAPI_MakePolygon()
                        for _qx, _qy in _rp:
                            _poly.Add(gp_Pnt(_qx, _qy, 0.0))
                        _poly.Close()
                        _face = BRepBuilderAPI_MakeFace(_poly.Wire()).Face()
                        _ang = math.radians(float(f.revolve_angle or 360.0))
                        _rev = BRepPrimAPI_MakeRevol(_face, gp_Ax1(_axo, _axd), _ang).Shape()
                        if f.revolve_op == "cut":
                            solid = BRepAlgoAPI_Cut(solid, _rev).Shape()
                        else:
                            solid = BRepAlgoAPI_Fuse(solid, _rev).Shape()
                except Exception:
                    pass
            elif f.type == "shell" and f.depth > 0.2:
                # 顶面开口等壁厚抽壳（OpenCASCADE MakeThickSolid）
                try:
                    from OCP.BRepAdaptor import BRepAdaptor_Surface
                    from OCP.GeomAbs import GeomAbs_Plane
                    from OCP.BRepOffsetAPI import BRepOffsetAPI_MakeThickSolid
                    from OCP.collections import List_TopoDS_Shape

                    _closing = List_TopoDS_Shape()
                    _sexp = TopExp_Explorer(solid, TopAbs_FACE)
                    while _sexp.More():
                        _sfa = _ocp_face(_sexp.Current())
                        _sad = BRepAdaptor_Surface(_sfa)
                        if _sad.GetType() == GeomAbs_Plane:
                            _sn = _sad.Plane().Axis().Direction()
                            _sloc = _sad.Plane().Location()
                            if abs(abs(_sn.Z()) - 1.0) < 1e-6 and abs(_sloc.Z()) < 0.05:
                                _closing.Append(_sfa)
                        _sexp.Next()
                    if _closing.Size() > 0:
                        _smk = BRepOffsetAPI_MakeThickSolid()
                        _smk.MakeThickSolidByJoin(solid, _closing, -float(f.depth), 1e-3)
                        _smk.Build()
                        if _smk.IsDone():
                            solid = _smk.Shape()
                            _notes.append('抽壳已生效（顶面开口等壁厚）')
                        else:
                            _notes.append('抽壳未能生效：几何太复杂。试试用 ↑↓ 把抽壳特征移到特征树最前（先抽壳再挖孔/型腔）')
                except Exception:
                    _notes.append('抽壳未能生效：几何太复杂。试试用 ↑↓ 把抽壳特征移到特征树最前（先抽壳再挖孔/型腔）')
            elif f.type in ("pocket", "slot") and f.depth > 0.2:
                if len(f.polygon_points) >= 3:
                    poly = BRepBuilderAPI_MakePolygon()
                    for pt in f.polygon_points:
                        poly.Add(gp_Pnt(float(pt[0]), float(pt[1]), -f.depth))
                    poly.Close()
                    p_face = BRepBuilderAPI_MakeFace(poly.Wire()).Face()
                    prism = BRepPrimAPI_MakePrism(p_face, gp_Vec(0.0, 0.0, f.depth + 1.0)).Shape()
                    solid = BRepAlgoAPI_Cut(solid, prism).Shape()
                elif f.length and f.width and (f.corner_radius or 0.0) > 0.05:
                    # 圆角型腔/腰形槽：按 corner_radius 造圆角矩形棱柱（原来按直角方盒，体积/网格都不对）
                    _rpts = _rounded_rect_pts(f.x, f.y, f.length, f.width, f.corner_radius)
                    poly_r = BRepBuilderAPI_MakePolygon()
                    for _rx, _ry in _rpts:
                        poly_r.Add(gp_Pnt(_rx, _ry, -f.depth))
                    poly_r.Close()
                    _rf = BRepBuilderAPI_MakeFace(poly_r.Wire()).Face()
                    _rp = BRepPrimAPI_MakePrism(_rf, gp_Vec(0.0, 0.0, f.depth + 1.0)).Shape()
                    solid = BRepAlgoAPI_Cut(solid, _rp).Shape()
                elif f.length and f.width:
                    box = BRepPrimAPI_MakeBox(
                        gp_Pnt(f.x - f.length / 2.0, f.y - f.width / 2.0, -f.depth),
                        f.length,
                        f.width,
                        f.depth + 1.0,
                    ).Shape()
                    solid = BRepAlgoAPI_Cut(solid, box).Shape()

        # 3. 若设置了外四角/单角倒圆角 R (edge_fillet / corner_fillets) 或顶面外边/单边倒斜角 C (edge_chamfer / edge_chamfers)，执行 OCP 工业倒角/圆角
        edge_fn = getattr(TopoDS, "Edge", None) or getattr(TopoDS, "Edge_s")
        has_any_fillet = part.edge_fillet > 0.2 or any(v > 0.2 for v in (part.corner_fillets or {}).values())
        if has_any_fillet and part.part_shape == "rectangular":
            try:
                max_r = min(part.length_x * 0.4, part.width_y * 0.4)
                cf = part.corner_fillets or {}
                mk_fil = BRepFilletAPI_MakeFillet(solid)
                e_exp = TopExp_Explorer(solid, TopAbs_EDGE)
                added = 0
                while e_exp.More():
                    ed = edge_fn(e_exp.Current())
                    eb = Bnd_Box()
                    _ocp_add_bbox(ed, eb)
                    x1, y1, z1, x2, y2, z2 = _ocp_bbox_bounds(eb)
                    # 竖直外棱边（按左下 fl / 右下 fr / 右上 br / 左上 bl 分别取半径）
                    if abs(x2 - x1) < 0.1 and abs(y2 - y1) < 0.1 and (z2 - z1) >= part.thickness_z * 0.8:
                        ck = None
                        if x1 < 0.2 and y1 < 0.2:
                            ck = "fl"
                        elif x1 > part.length_x - 0.2 and y1 < 0.2:
                            ck = "fr"
                        elif x1 > part.length_x - 0.2 and y1 > part.width_y - 0.2:
                            ck = "br"
                        elif x1 < 0.2 and y1 > part.width_y - 0.2:
                            ck = "bl"
                        if ck is not None:
                            r_val = float(cf.get(ck, part.edge_fillet))
                            if r_val > 0.2:
                                mk_fil.Add(min(r_val, max_r), ed)
                                added += 1
                    e_exp.Next()
                if added > 0:
                    mk_fil.Build()
                    if mk_fil.IsDone():
                        solid = mk_fil.Shape()
            except Exception:
                pass

        ec_map = part.edge_chamfers or {}
        has_per_edge_ch = any(v > 0.15 for v in ec_map.values())
        if part.edge_chamfer > 0.15 or has_per_edge_ch:
            try:
                mk_ch = BRepFilletAPI_MakeChamfer(solid)
                e_exp = TopExp_Explorer(solid, TopAbs_EDGE)
                added = 0
                while e_exp.More():
                    ed = edge_fn(e_exp.Current())
                    eb = Bnd_Box()
                    _ocp_add_bbox(ed, eb)
                    x1, y1, z1, x2, y2, z2 = _ocp_bbox_bounds(eb)
                    # 位于 Z=0 顶面的外棱边
                    if abs(z1) < 0.15 and abs(z2) < 0.15:
                        if part.part_shape == "circular":
                            if x2 - x1 > part.length_x * 0.5:
                                mk_ch.Add(min(part.edge_chamfer or 0.5, part.thickness_z * 0.35, 4.0), ed)
                                added += 1
                        elif has_per_edge_ch:
                            c_edge = 0.0
                            if abs(y1) < 0.2 and abs(y2) < 0.2:
                                c_edge = float(ec_map.get("top_front", 0.0))
                            elif abs(y1 - part.width_y) < 0.2 and abs(y2 - part.width_y) < 0.2:
                                c_edge = float(ec_map.get("top_back", 0.0))
                            elif abs(x1) < 0.2 and abs(x2) < 0.2:
                                c_edge = float(ec_map.get("top_left", 0.0))
                            elif abs(x1 - part.length_x) < 0.2 and abs(x2 - part.length_x) < 0.2:
                                c_edge = float(ec_map.get("top_right", 0.0))
                            if c_edge > 0.15:
                                mk_ch.Add(min(c_edge, part.thickness_z * 0.35, 4.0), ed)
                                added += 1
                        else:
                            if (
                                abs(y1) < 0.2
                                or abs(y1 - part.width_y) < 0.2
                                or abs(y2 - part.width_y) < 0.2
                                or abs(x1) < 0.2
                                or abs(x1 - part.length_x) < 0.2
                                or abs(x2 - part.length_x) < 0.2
                            ):
                                c_val = min(part.edge_chamfer, part.thickness_z * 0.35, 4.0)
                                mk_ch.Add(c_val, ed)
                                added += 1
                    e_exp.Next()
                if added > 0:
                    mk_ch.Build()
                    if mk_ch.IsDone():
                        solid = mk_ch.Shape()
            except Exception:
                pass

        # 3b. 顶面外边圆润倒圆角 R (top_fillet / top_edge_fillets)
        tef_map = part.top_edge_fillets or {}
        has_per_edge_tf = any(v > 0.15 for v in tef_map.values())
        if part.top_fillet > 0.15 or has_per_edge_tf:
            try:
                mk_tf = BRepFilletAPI_MakeFillet(solid)
                e_exp = TopExp_Explorer(solid, TopAbs_EDGE)
                added = 0
                while e_exp.More():
                    ed = edge_fn(e_exp.Current())
                    eb = Bnd_Box()
                    _ocp_add_bbox(ed, eb)
                    x1, y1, z1, x2, y2, z2 = _ocp_bbox_bounds(eb)
                    if abs(z1) < 0.15 and abs(z2) < 0.15:
                        if part.part_shape == "circular":
                            if x2 - x1 > part.length_x * 0.5:
                                r_val = min(part.top_fillet or 2.0, part.thickness_z * 0.4, 6.0)
                                mk_tf.Add(r_val, ed)
                                added += 1
                        elif has_per_edge_tf:
                            r_edge = 0.0
                            if abs(y1) < 0.2 and abs(y2) < 0.2:
                                r_edge = float(tef_map.get("top_front", 0.0))
                            elif abs(y1 - part.width_y) < 0.2 and abs(y2 - part.width_y) < 0.2:
                                r_edge = float(tef_map.get("top_back", 0.0))
                            elif abs(x1) < 0.2 and abs(x2) < 0.2:
                                r_edge = float(tef_map.get("top_left", 0.0))
                            elif abs(x1 - part.length_x) < 0.2 and abs(x2 - part.length_x) < 0.2:
                                r_edge = float(tef_map.get("top_right", 0.0))
                            if r_edge > 0.15:
                                mk_tf.Add(min(r_edge, part.thickness_z * 0.4, 6.0), ed)
                                added += 1
                        else:
                            if (
                                abs(y1) < 0.2
                                or abs(y1 - part.width_y) < 0.2
                                or abs(y2 - part.width_y) < 0.2
                                or abs(x1) < 0.2
                                or abs(x1 - part.length_x) < 0.2
                                or abs(x2 - part.length_x) < 0.2
                            ):
                                r_val = min(part.top_fillet, part.thickness_z * 0.4, 6.0)
                                mk_tf.Add(r_val, ed)
                                added += 1
                    e_exp.Next()
                if added > 0:
                    mk_tf.Build()
                    if mk_tf.IsDone():
                        solid = mk_tf.Shape()
            except Exception:
                pass

        # 3c. 圆形孔口倒斜角 C 或圆润倒圆角 R（支持顶面 Z=0 与通孔底面 Z=-thickness_z，每颗孔独立 try/except 隔离保证拓扑稳定）
        for hf in part.features:
            if not hf.enabled or hf.type != "hole" or not hf.diameter:
                continue
            want_hc = hf.chamfer if hf.chamfer > 0.15 else 0.0
            want_hr = hf.top_fillet if hf.top_fillet > 0.15 else 0.0
            is_through = bool(hf.through) or (hf.depth >= part.thickness_z - 0.15)
            want_bc = (hf.bottom_chamfer if hf.bottom_chamfer > 0.15 else 0.0) if is_through else 0.0
            want_br = (hf.bottom_fillet if hf.bottom_fillet > 0.15 else 0.0) if is_through else 0.0
            if want_hc <= 0.15 and want_hr <= 0.15 and want_bc <= 0.15 and want_br <= 0.15:
                continue
            hr_rad = hf.diameter / 2.0
            max_bevel_z = (part.thickness_z * 0.42) if ((want_hc > 0.15 or want_hr > 0.15) and (want_bc > 0.15 or want_br > 0.15)) else (hf.depth * 0.6)
            for _z_target, _w_r, _w_c in (
                (0.0, want_hr, want_hc),
                (-part.thickness_z, want_br, want_bc),
            ):
                if _w_r <= 0.15 and _w_c <= 0.15:
                    continue
                try:
                    e_exp = TopExp_Explorer(solid, TopAbs_EDGE)
                    target_edges = []
                    while e_exp.More():
                        ed = edge_fn(e_exp.Current())
                        eb = Bnd_Box()
                        _ocp_add_bbox(ed, eb)
                        x1, y1, z1, x2, y2, z2 = _ocp_bbox_bounds(eb)
                        if abs(z1 - _z_target) < 0.15 and abs(z2 - _z_target) < 0.15:
                            ecx = (x1 + x2) / 2.0
                            ecy = (y1 + y2) / 2.0
                            er = max(x2 - x1, y2 - y1) / 2.0
                            if abs(ecx - hf.x) < 0.8 and abs(ecy - hf.y) < 0.8 and abs(er - hr_rad) < 0.8:
                                target_edges.append(ed)
                        e_exp.Next()
                    if target_edges:
                        if _w_r > 0.15:
                            mk_hf = BRepFilletAPI_MakeFillet(solid)
                            for te in target_edges:
                                mk_hf.Add(min(_w_r, hr_rad * 0.6, max_bevel_z), te)
                            mk_hf.Build()
                            if mk_hf.IsDone():
                                solid = mk_hf.Shape()
                        elif _w_c > 0.15:
                            mk_hc = BRepFilletAPI_MakeChamfer(solid)
                            for te in target_edges:
                                mk_hc.Add(min(_w_c, hr_rad * 0.6, max_bevel_z), te)
                            mk_hc.Build()
                            if mk_hc.IsDone():
                                solid = mk_hc.Shape()
                except Exception:
                    pass

        # 3d. 型腔/直槽顶口与凸台顶边倒斜角 C / 圆润倒圆角 R（每特征独立 try/except 隔离）
        for bf in part.features:
            if not bf.enabled or bf.type not in ("pocket", "slot", "boss"):
                continue
            want_c = bf.chamfer if bf.chamfer > 0.15 else 0.0
            want_r = bf.top_fillet if bf.top_fillet > 0.15 else 0.0
            if want_c <= 0.15 and want_r <= 0.15:
                continue
            try:
                z_tgt = float(bf.depth) if bf.type == "boss" else 0.0
                if bf.type == "boss" and bf.boss_shape == "circle":
                    hx = hy = float(bf.diameter or bf.width or 20.0) / 2.0
                elif bf.length and bf.width:
                    hx, hy = float(bf.length) / 2.0, float(bf.width) / 2.0
                elif bf.polygon_points and len(bf.polygon_points) >= 3:
                    xs_p = [float(p[0]) for p in bf.polygon_points]
                    ys_p = [float(p[1]) for p in bf.polygon_points]
                    hx = (max(xs_p) - min(xs_p)) / 2.0
                    hy = (max(ys_p) - min(ys_p)) / 2.0
                else:
                    continue
                b_limit = min(want_r or want_c, hx * 0.4, hy * 0.4, float(bf.depth or 2.0) * 0.55, 3.5)
                if b_limit < 0.15:
                    continue
                e_exp = TopExp_Explorer(solid, TopAbs_EDGE)
                target_edges = []
                while e_exp.More():
                    ed = edge_fn(e_exp.Current())
                    eb = Bnd_Box()
                    _ocp_add_bbox(ed, eb)
                    x1, y1, z1, x2, y2, z2 = _ocp_bbox_bounds(eb)
                    if abs(z1 - z_tgt) < 0.15 and abs(z2 - z_tgt) < 0.15:
                        ecx = (x1 + x2) / 2.0
                        ecy = (y1 + y2) / 2.0
                        if abs(ecx - bf.x) <= hx + 0.6 and abs(ecy - bf.y) <= hy + 0.6:
                            # 对型腔/槽排除掉零件外框边（防止误倒零件外边）
                            if bf.type in ("pocket", "slot"):
                                if (
                                    x1 < 0.25 or x2 > part.length_x - 0.25
                                    or y1 < 0.25 or y2 > part.width_y - 0.25
                                ):
                                    e_exp.Next()
                                    continue
                            target_edges.append(ed)
                    e_exp.Next()
                if target_edges:
                    if want_r > 0.15:
                        mk_bf = BRepFilletAPI_MakeFillet(solid)
                        for te in target_edges:
                            mk_bf.Add(b_limit, te)
                        mk_bf.Build()
                        if mk_bf.IsDone():
                            solid = mk_bf.Shape()
                    elif want_c > 0.15:
                        mk_bc = BRepFilletAPI_MakeChamfer(solid)
                        for te in target_edges:
                            mk_bc.Add(b_limit, te)
                        mk_bc.Build()
                        if mk_bc.IsDone():
                            solid = mk_bc.Shape()
            except Exception:
                pass
        try:
            _BUILD_NOTES[_shape_key(part)] = _notes
        except Exception:
            pass
        return solid
    except Exception:
        import traceback
        traceback.print_exc()
        return None


# ---------------------------------------------------------------------------
# 统一缓存（同一几何哈希只算一次；最多留 6 个实体 / 3 个网格，防内存失控）
# ---------------------------------------------------------------------------
_LOCK = threading.RLock()
_SHAPE_CACHE: "OrderedDict[str, object]" = OrderedDict()
_STATS_CACHE: "OrderedDict[str, dict]" = OrderedDict()
_MESH_CACHE: "OrderedDict[str, dict]" = OrderedDict()
_SHAPE_MAX = 6
_MESH_MAX = 3


def _shape_key(part: PartModel) -> str:
    dump = part.model_dump(mode="json")
    for k in ("id", "name", "notes", "sketch_dimensions"):
        dump.pop(k, None)
    blob = json.dumps(dump, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha1(blob.encode("utf-8")).hexdigest()


def get_cached_shape(part: PartModel):
    """带缓存的 build_solid（形状是不可变的几何对象，只读使用）。"""
    key = _shape_key(part)
    with _LOCK:
        if key in _SHAPE_CACHE:
            _SHAPE_CACHE.move_to_end(key)
            return _SHAPE_CACHE[key]
    shape = build_solid(part)
    if shape is not None:
        with _LOCK:
            _SHAPE_CACHE[key] = shape
            _SHAPE_CACHE.move_to_end(key)
            while len(_SHAPE_CACHE) > _SHAPE_MAX:
                _SHAPE_CACHE.popitem(last=False)
    return shape


def _count_topology(shape, kind) -> int:
    n = 0
    exp = TopExp_Explorer(shape, kind)
    while exp.More():
        n += 1
        exp.Next()
    return n


def _stats_of_shape(shape) -> dict:
    vp = GProp_GProps()
    BRepGProp.VolumeProperties_s(shape, vp)
    sp = GProp_GProps()
    BRepGProp.SurfaceProperties_s(shape, sp)
    box = Bnd_Box()
    _ocp_add_bbox(shape, box)
    x1, y1, z1, x2, y2, z2 = _ocp_bbox_bounds(box)
    try:
        valid = bool(BRepCheck_Analyzer(shape).IsValid())
    except Exception:
        valid = False
    return {
        "available": True,
        "valid": valid,
        "volume_mm3": round(float(vp.Mass()), 2),
        "area_mm2": round(float(sp.Mass()), 2),
        "faces": _count_topology(shape, TopAbs_FACE),
        "edges": _count_topology(shape, TopAbs_EDGE),
        "solids": _count_topology(shape, TopAbs_SOLID),
        "bbox": [round(float(v), 3) for v in (x1, y1, z1, x2, y2, z2)],
    }


def solid_stats(part: PartModel) -> dict:
    """实体体检：体积/面积/包围盒/面数/拓扑有效性（带缓存）。"""
    if not HAS_OCP:
        return {"available": False, "reason": "未安装 OpenCASCADE (cadquery-ocp)"}
    key = _shape_key(part)
    with _LOCK:
        if key in _STATS_CACHE:
            return dict(_STATS_CACHE[key])
    shape = get_cached_shape(part)
    if shape is None:
        return {"available": False, "reason": "实体构建失败（特征拓扑异常）"}
    try:
        stats = _stats_of_shape(shape)
        stats["notes"] = list(_BUILD_NOTES.get(key, []))
    except Exception:
        import traceback
        traceback.print_exc()
        return {"available": False, "reason": "实体统计失败"}
    with _LOCK:
        _STATS_CACHE[key] = stats
        _STATS_CACHE.move_to_end(key)
        while len(_STATS_CACHE) > _SHAPE_MAX:
            _STATS_CACHE.popitem(last=False)
    return dict(stats)


def tessellate_part(part: PartModel, deflection: float = 0.15) -> dict:
    """BRepMesh 三角化：给前端 3D 显示用的 positions / normals / indices。"""
    if not HAS_OCP:
        return {"available": False, "reason": "未安装 OpenCASCADE (cadquery-ocp)"}
    deflection = max(0.02, min(1.0, float(deflection)))
    key = f"{_shape_key(part)}|{deflection:.3f}"
    with _LOCK:
        if key in _MESH_CACHE:
            _MESH_CACHE.move_to_end(key)
            return _MESH_CACHE[key]
    shape = get_cached_shape(part)
    if shape is None:
        return {"available": False, "reason": "实体构建失败（特征拓扑异常）"}
    try:
        import numpy as np

        BRepMesh_IncrementalMesh(shape, deflection, False, 0.5, True)
        positions: list[float] = []
        indices: list[int] = []
        exp = TopExp_Explorer(shape, TopAbs_FACE)
        while exp.More():
            face = _ocp_face(exp.Current())
            loc = TopLoc_Location()
            tri = getattr(BRep_Tool, "Triangulation", None) or getattr(BRep_Tool, "Triangulation_s")
            tri = tri(face, loc) if callable(tri) else None
            if tri is not None:
                trsf = loc.Transformation()
                base = len(positions) // 3
                for i in range(1, tri.NbNodes() + 1):
                    p = tri.Node(i).Transformed(trsf)
                    positions.extend([p.X(), p.Y(), p.Z()])
                reversed_face = face.Orientation() == TopAbs_REVERSED
                for ti in range(1, tri.NbTriangles() + 1):
                    n1, n2, n3 = tri.Triangle(ti).Get()
                    if reversed_face:
                        n2, n3 = n3, n2
                    indices.extend([base + n1 - 1, base + n2 - 1, base + n3 - 1])
            exp.Next()

        pos = np.asarray(positions, dtype=np.float64).reshape(-1, 3)
        idx = np.asarray(indices, dtype=np.int64).reshape(-1, 3)
        if len(idx) > 0:
            v0 = pos[idx[:, 0]]
            v1 = pos[idx[:, 1]]
            v2 = pos[idx[:, 2]]
            fn = np.cross(v1 - v0, v2 - v0)
            normals = np.zeros_like(pos)
            for k in range(3):
                np.add.at(normals, idx[:, k], fn)
            lens = np.linalg.norm(normals, axis=1, keepdims=True)
            lens[lens < 1e-12] = 1.0
            normals = normals / lens
        else:
            normals = np.zeros_like(pos)

        out = {
            "available": True,
            "deflection": deflection,
            "vertex_count": int(len(pos)),
            "triangle_count": int(len(idx)),
            "positions": np.round(pos, 3).ravel().tolist(),
            "normals": np.round(normals, 3).ravel().tolist(),
            "indices": idx.ravel().tolist(),
        }
        with _LOCK:
            _MESH_CACHE[key] = out
            _MESH_CACHE.move_to_end(key)
            while len(_MESH_CACHE) > _MESH_MAX:
                _MESH_CACHE.popitem(last=False)
        return out
    except Exception:
        import traceback
        traceback.print_exc()
        return {"available": False, "reason": "三角化失败"}


def solid_payload(part: PartModel, deflection: float = 0.15) -> dict:
    """给 /api/solid/mesh 的合并返回：stats + mesh。"""
    stats = solid_stats(part)
    if not stats.get("available"):
        return {"available": False, "reason": stats.get("reason"), "stats": stats}
    mesh = tessellate_part(part, deflection)
    return {
        "available": bool(mesh.get("available")),
        "stats": stats,
        "mesh": mesh,
    }
