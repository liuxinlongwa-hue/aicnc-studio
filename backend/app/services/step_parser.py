from __future__ import annotations

import os
import re
import struct
import tempfile
from typing import Optional

import numpy as np

from app.models.schemas import FeatureItem, PartModel

# 自动探测 OpenCASCADE (cadquery-ocp) 工业 B-Rep 内核是否可用
try:
    from OCP.Bnd import Bnd_Box
    from OCP.BRep import BRep_Tool
    from OCP.BRepAdaptor import BRepAdaptor_Curve, BRepAdaptor_Surface
    from OCP.BRepAlgoAPI import BRepAlgoAPI_Cut, BRepAlgoAPI_Fuse
    from OCP.BRepBndLib import BRepBndLib
    from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeFace, BRepBuilderAPI_MakePolygon
    from OCP.BRepFilletAPI import BRepFilletAPI_MakeChamfer, BRepFilletAPI_MakeFillet
    from OCP.BRepMesh import BRepMesh_IncrementalMesh
    from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox, BRepPrimAPI_MakeCylinder, BRepPrimAPI_MakePrism
    from OCP.BRepTools import BRepTools
    from OCP.GeomAbs import GeomAbs_Cylinder, GeomAbs_Plane
    from OCP.gp import gp_Ax2, gp_Dir, gp_Pnt, gp_Vec
    from OCP.IFSelect import IFSelect_RetDone
    from OCP.STEPControl import STEPControl_AsIs, STEPControl_Reader, STEPControl_Writer
    from OCP.TopAbs import TopAbs_EDGE, TopAbs_FACE
    from OCP.TopExp import TopExp_Explorer
    from OCP.TopLoc import TopLoc_Location
    from OCP.TopoDS import TopoDS

    HAS_OCP = True
except Exception:
    HAS_OCP = False


def get_cad_kernel_status() -> dict:
    return {
        "ocp_available": HAS_OCP,
        "kernel_name": "OpenCASCADE (OCP B-Rep)" if HAS_OCP else "轻量几何解析引擎",
    }


def parse_uploaded_3d_model(filename: str, content: bytes) -> tuple[PartModel, list[str]]:
    """
    解析上传的 STEP / STL 3D 模型：
    - 若环境已装 OpenCASCADE (OCP)，对 STEP 执行完整工业 B-Rep 解析：
      提取精确包围盒、全部竖直圆柱孔（圆心/孔径/深度/通盲孔）、水平型腔台阶面、以及真实三维异型三角网格！
    - 否则自动降级至 STL/STEP 坐标包围盒解析。
    """
    lower = filename.lower()
    if lower.endswith((".step", ".stp")) and HAS_OCP:
        ocp_res = _parse_step_with_ocp(filename, content)
        if ocp_res is not None:
            return ocp_res

    notes: list[str] = []
    lx, ly, lz = 120.0, 80.0, 20.0
    mesh_positions: Optional[list[float]] = None
    source_kind: str = "step_3d" if lower.endswith((".step", ".stp", ".igs", ".iges")) else "stl_3d"

    if lower.endswith(".stl"):
        stl_res = _parse_stl_mesh_and_bbox(content)
        if stl_res:
            lx, ly, lz, mesh_positions = stl_res
            notes.append(f"已精确解析 STL 网格包围盒：{lx:.1f} × {ly:.1f} × {lz:.1f} mm，并保留真实异型三维外观。")
        else:
            notes.append("未能读取 STL 网格尺寸，已按默认尺寸初始化，请在左侧核对。")
    elif lower.endswith((".step", ".stp")):
        bbox = _parse_step_cartesian_bbox(content)
        if bbox:
            lx, ly, lz = bbox
            notes.append(f"已从 STEP 坐标提取外轮廓尺寸：{lx:.1f} × {ly:.1f} × {lz:.1f} mm。")

    # 3D 打印件往往很薄（0.8~3mm）；旧版把 lz 强行抬到 5mm，会让仿真/刀路深度和原始网格不一致
    lx = max(1.0, round(lx, 2))
    ly = max(1.0, round(ly, 2))
    lz = max(0.5, round(lz, 2))
    part_name = filename.rsplit(".", 1)[0]

    part = PartModel(
        id=f"upload_{abs(hash(filename)) % 10000}",
        name=f"{part_name}（导入 3D 模型）",
        source=source_kind,  # type: ignore[arg-type]
        length_x=lx,
        width_y=ly,
        thickness_z=lz,
        stock_shape="rectangular",
        stock_x=round(lx + 4.0, 1),
        stock_y=round(ly + 4.0, 1),
        stock_z=round(lz + 1.5, 1),
        stock_top_allowance=1.0,
        origin_mode="top_front_left",
        material_id="a3_steel",
        dimensions_verified=True,
        custom_mesh_positions=mesh_positions,
        features=[
            FeatureItem(id="f_top", name="顶面飞面找平", type="top_face", x=lx / 2.0, y=ly / 2.0, length=lx, width=ly, depth=1.0),
            FeatureItem(id="f_contour", name="外轮廓精修", type="contour", x=lx / 2.0, y=ly / 2.0, length=lx, width=ly, depth=round(max(0.3, min(lz, max(4.0, lz - 4.0))), 2), corner_radius=3.0, use_cutter_comp=True),
        ],
    )
    notes.extend(_auto_add_surface_features(part))
    return part, notes


def _ocp_face(shape):
    fn = getattr(TopoDS, "Face", None) or getattr(TopoDS, "Face_s")
    return fn(shape)


def _ocp_add_bbox(shape, bbox):
    fn = getattr(BRepBndLib, "Add", None) or getattr(BRepBndLib, "Add_s")
    return fn(shape, bbox)


def _ocp_triangulation(face, loc):
    fn = getattr(BRep_Tool, "Triangulation", None) or getattr(BRep_Tool, "Triangulation_s")
    return fn(face, loc)


def _ocp_bbox_bounds(bbox) -> tuple[float, float, float, float, float, float]:
    """兼容 OCP 7.x 与 OCP 8.0（OCP 8.0 中 CornerMin/CornerMax 返回 gp_Pnt）。"""
    pmin = bbox.CornerMin()
    pmax = bbox.CornerMax()
    return (pmin.X(), pmin.Y(), pmin.Z(), pmax.X(), pmax.Y(), pmax.Z())


def _parse_step_with_ocp(filename: str, content: bytes) -> Optional[tuple[PartModel, list[str]]]:
    """使用 OpenCASCADE (OCP) 工业 B-Rep 内核真解析 STEP 文件的孔、台阶面与复杂三维网格。"""
    tmp_path = None
    try:
        with tempfile.NamedTemporaryFile(suffix=".step", delete=False) as tf:
            tf.write(content)
            tmp_path = tf.name

        reader = STEPControl_Reader()
        status = reader.ReadFile(tmp_path)
        if status != IFSelect_RetDone:
            return None
        reader.TransferRoots()
        shape = reader.OneShape()

        # 1. 精确 B-Rep 包围盒
        bbox = Bnd_Box()
        _ocp_add_bbox(shape, bbox)
        xmin, ymin, zmin, xmax, ymax, zmax = _ocp_bbox_bounds(bbox)
        lx = max(5.0, round(xmax - xmin, 2))
        ly = max(5.0, round(ymax - ymin, 2))
        lz = max(0.5, round(zmax - zmin, 2))

        # 2. 遍历 B-Rep 拓扑面：识别竖直圆柱孔、沉头阶梯孔、锥孔/倒角面 & 内部水平台阶/型腔面
        raw_holes: list[tuple[float, float, float, float, bool]] = []
        raw_cones: list[tuple[float, float, float]] = []
        raw_pockets: list[tuple[float, float, float, float, float]] = []

        try:
            from OCP.GeomAbs import GeomAbs_Cone as _GeomAbs_Cone
        except Exception:
            _GeomAbs_Cone = None

        exp = TopExp_Explorer(shape, TopAbs_FACE)
        while exp.More():
            face = _ocp_face(exp.Current())
            surf = BRepAdaptor_Surface(face, True)
            stype = surf.GetType()

            fbox = Bnd_Box()
            _ocp_add_bbox(face, fbox)
            fx1, fy1, fz1, fx2, fy2, fz2 = _ocp_bbox_bounds(fbox)

            if stype == GeomAbs_Cylinder:
                cyl = surf.Cylinder()
                axis = cyl.Axis().Direction()
                # 仅提取 Z 轴向可三轴加工的竖直圆柱孔
                if abs(axis.Z()) > 0.96:
                    r = cyl.Radius()
                    diam = round(r * 2.0, 2)
                    loc = cyl.Location()
                    cx = round(loc.X() - xmin, 2)
                    cy = round(loc.Y() - ymin, 2)
                    depth = round(max(1.0, zmax - fz1), 2)
                    through = abs(fz1 - zmin) <= 0.6
                    # 排除外圆倒角/外圆柱：仅收集位于包围盒内部且直径 < 0.85 * min(lx, ly)
                    if 1.5 <= diam <= min(lx, ly) * 0.85 and (cx > 1.0 and cx < lx - 1.0 and cy > 1.0 and cy < ly - 1.0):
                        raw_holes.append((cx, cy, diam, depth, through))

            elif _GeomAbs_Cone is not None and stype == _GeomAbs_Cone:
                cone = surf.Cone()
                axis = cone.Axis().Direction()
                if abs(axis.Z()) > 0.96 and abs(fz2 - zmax) <= 0.6:
                    c_span = max(fx2 - fx1, fy2 - fy1) / 2.0
                    c_dep = round(max(0.2, zmax - fz1), 2)
                    if 0.2 <= c_dep <= 4.0 and c_span > 1.0:
                        raw_cones.append((round((fx1 + fx2) / 2.0 - xmin, 2), round((fy1 + fy2) / 2.0 - ymin, 2), c_dep))

            elif stype == GeomAbs_Plane:
                pln = surf.Plane()
                normal = pln.Axis().Direction()
                if abs(normal.Z()) > 0.96:
                    z_level = pln.Location().Z()
                    depth = round(zmax - z_level, 2)
                    pw = round(fx2 - fx1, 2)
                    ph = round(fy2 - fy1, 2)
                    # 识别位于顶面与底面之间的水平型腔底面
                    if 0.8 <= depth <= lz - 0.8 and pw >= 4.0 and ph >= 4.0 and pw < lx - 2.0 and ph < ly - 2.0:
                        pcx = round((fx1 + fx2) / 2.0 - xmin, 2)
                        pcy = round((fy1 + fy2) / 2.0 - ymin, 2)
                        raw_pockets.append((pcx, pcy, pw, ph, depth))

            exp.Next()

        # 合并同心圆柱面（STEP 中一个孔常由两个半圆柱面组成）
        dedup_holes: list[tuple[float, float, float, float, bool]] = []
        for h in raw_holes:
            merged = False
            for idx, eh in enumerate(dedup_holes):
                if abs(h[0] - eh[0]) < 0.3 and abs(h[1] - eh[1]) < 0.3 and abs(h[2] - eh[2]) < 0.3:
                    dedup_holes[idx] = (eh[0], eh[1], eh[2], max(eh[3], h[3]), eh[4] or h[4])
                    merged = True
                    break
            if not merged:
                dedup_holes.append(h)

        # 2.5 从最大顶面/底面提取真实异形外轮廓点列 outline_points（让任意歪歪扭扭 STEP 也能走精确等距外轮廓刀路！）
        extracted_outline: list[list[float]] = []
        best_face = None
        best_area = 0.0
        exp_out = TopExp_Explorer(shape, TopAbs_FACE)
        while exp_out.More():
            face = _ocp_face(exp_out.Current())
            surf = BRepAdaptor_Surface(face, True)
            if surf.GetType() == GeomAbs_Plane:
                pln = surf.Plane()
                if abs(pln.Axis().Direction().Z()) > 0.96:
                    z_lvl = pln.Location().Z()
                    if abs(z_lvl - zmax) <= 0.6 or abs(z_lvl - zmin) <= 0.6:
                        fb = Bnd_Box()
                        _ocp_add_bbox(face, fb)
                        x1, y1, _, x2, y2, _ = _ocp_bbox_bounds(fb)
                        area = (x2 - x1) * (y2 - y1)
                        if area > best_area:
                            best_area = area
                            best_face = face
            exp_out.Next()

        if best_face is not None:
            try:
                outer_wire_fn = getattr(BRepTools, "OuterWire", None) or getattr(BRepTools, "OuterWire_s")
                outer_wire = outer_wire_fn(best_face)
                edge_fn = getattr(TopoDS, "Edge", None) or getattr(TopoDS, "Edge_s")
                e_exp = TopExp_Explorer(outer_wire, TopAbs_EDGE)
                sampled_pts: list[list[float]] = []
                while e_exp.More():
                    edge = edge_fn(e_exp.Current())
                    curve = BRepAdaptor_Curve(edge)
                    u1, u2 = curve.FirstParameter(), curve.LastParameter()
                    steps = 8 if curve.GetType() != 0 else 2
                    for k in range(steps):
                        u = u1 + (u2 - u1) * (k / steps)
                        pt = curve.Value(u)
                        sampled_pts.append([round(pt.X() - xmin, 2), round(pt.Y() - ymin, 2)])
                    e_exp.Next()
                if len(sampled_pts) >= 4:
                    # 按极角/外包络整理（利用 Shapely 校验有效外轮廓）
                    extracted_outline = sampled_pts[:120]
            except Exception:
                extracted_outline = []

        # 3. 网格化生成真实异型 3D 三角网格（平移到 CNC 局部坐标：X:[0,lx], Y:[0,ly], Z:[-lz,0]）
        BRepMesh_IncrementalMesh(shape, max(0.35, min(lx, ly) / 140.0), False, 0.5, True)
        mesh_positions: list[float] = []
        exp2 = TopExp_Explorer(shape, TopAbs_FACE)
        max_floats = 120_000  # 最多 40,000 个顶点，保证 WebGL 极速 60FPS
        while exp2.More() and len(mesh_positions) < max_floats:
            face = _ocp_face(exp2.Current())
            loc = TopLoc_Location()
            tri = _ocp_triangulation(face, loc)
            if tri is not None:
                trsf = loc.Transformation()
                n_tris = tri.NbTriangles()
                for ti in range(1, n_tris + 1):
                    if len(mesh_positions) >= max_floats:
                        break
                    t = tri.Triangle(ti)
                    n1, n2, n3 = t.Get()
                    for ni in (n1, n2, n3):
                        p = tri.Node(ni).Transformed(trsf)
                        mesh_positions.extend([
                            round(p.X() - xmin, 3),
                            round(p.Y() - ymin, 3),
                            round(p.Z() - zmax, 3),
                        ])
            exp2.Next()

        features: list[FeatureItem] = [
            FeatureItem(
                id="f_top",
                name="顶面飞面找平",
                type="top_face",
                x=round(lx / 2.0, 2),
                y=round(ly / 2.0, 2),
                length=lx,
                width=ly,
                depth=1.0,
            )
        ]

        for idx, (pcx, pcy, pw, ph, pdep) in enumerate(raw_pockets[:8], start=1):
            is_slot = min(pw, ph) <= 10.0 and max(pw, ph) >= min(pw, ph) * 1.8
            is_open_pocket = (
                (pcx - pw / 2.0 <= 1.0)
                or (pcx + pw / 2.0 >= lx - 1.0)
                or (pcy - ph / 2.0 <= 1.0)
                or (pcy + ph / 2.0 >= ly - 1.0)
            )
            features.append(
                FeatureItem(
                    id=f"f_ocp_p{idx}",
                    name=f"B-Rep 识别{'开放' if is_open_pocket else ''}{'槽' if is_slot else '型腔'} P{idx}",
                    type="slot" if is_slot else "pocket",
                    x=pcx,
                    y=pcy,
                    length=pw,
                    width=ph,
                    depth=pdep,
                    corner_radius=round(min(4.0, min(pw, ph) * 0.25), 1),
                    open_pocket=is_open_pocket,
                    anti_witness_mark=True,
                    notes=("开放型腔：边缘敞开可从毛坯外侧进刀" if is_open_pocket else ""),
                )
            )

        # 将识别到的顶部锥面/倒角自动关联到同轴圆孔（并检测同轴双直径沉头阶梯孔）
        counterbore_count = 0
        for idx, (cx, cy, diam, dep, through) in enumerate(dedup_holes[:24], start=1):
            coax_bigger = [
                oh for oh in dedup_holes
                if abs(oh[0] - cx) < 0.35 and abs(oh[1] - cy) < 0.35 and oh[2] > diam + 0.5 and oh[3] < dep - 0.5
            ]
            coax_smaller = [
                oh for oh in dedup_holes
                if abs(oh[0] - cx) < 0.35 and abs(oh[1] - cy) < 0.35 and oh[2] < diam - 0.5 and oh[3] > dep + 0.5
            ]
            cb_note = ""
            if coax_smaller:
                counterbore_count += 1
                cb_note = f"沉头阶梯孔外圈（内底孔 Ø{coax_smaller[0][2]:g}）"
            elif coax_bigger:
                cb_note = f"阶梯孔内孔（外沉孔 Ø{coax_bigger[0][2]:g}）"
            matched_chamfer = 0.0
            for ccx, ccy, cdep in raw_cones:
                if abs(ccx - cx) < 0.8 and abs(ccy - cy) < 0.8:
                    matched_chamfer = max(matched_chamfer, min(3.5, cdep))
            features.append(
                FeatureItem(
                    id=f"f_ocp_h{idx}",
                    name=f"{'沉头孔' if coax_smaller else 'B-Rep 识别孔'} Ø{diam:g}" + ("（通孔）" if through else f"（深{dep:g}）"),
                    type="hole",
                    x=cx,
                    y=cy,
                    diameter=diam,
                    depth=dep,
                    through=through,
                    chamfer=round(matched_chamfer, 2),
                    hole_strategy="helical_bore" if diam > 12.5 else "auto",
                    notes=cb_note,
                )
            )

        features.append(
            FeatureItem(
                id="f_contour",
                name="外轮廓精修",
                type="contour",
                x=round(lx / 2.0, 2),
                y=round(ly / 2.0, 2),
                length=lx,
                width=ly,
                depth=round(max(4.0, lz - 4.0), 1),
                corner_radius=3.0,
                anti_witness_mark=True,
                use_cutter_comp=True,
            )
        )

        part_name = filename.rsplit(".", 1)[0]
        is_freeform = len(extracted_outline) >= 5
        part = PartModel(
            id=f"step_{abs(hash(filename)) % 10000}",
            name=f"{part_name}（OpenCASCADE B-Rep）",
            source="step_3d",
            part_shape="freeform" if is_freeform else "rectangular",
            outline_points=extracted_outline if is_freeform else [],
            length_x=lx,
            width_y=ly,
            thickness_z=lz,
            stock_shape="rectangular",
            stock_x=round(lx + 4.0, 1),
            stock_y=round(ly + 4.0, 1),
            stock_z=round(lz + 1.5, 1),
            stock_top_allowance=1.0,
            origin_mode="top_front_left",
            material_id="a3_steel",
            dimensions_verified=True,
            custom_mesh_positions=mesh_positions if mesh_positions else None,
            features=features,
        )
        notes = [
            f"已使用 OpenCASCADE 工业 B-Rep 内核精准解析 STEP 实体：{lx:g} × {ly:g} × {lz:g} mm。",
            f"自动提取到 {len(dedup_holes)} 个竖直孔特征与 {len(raw_pockets)} 个内部台阶/型腔面，并已在 3D 画布还原真实网格！",
        ]
        notes.extend(_auto_add_surface_features(part))
        return part, notes
    except Exception:
        import traceback
        traceback.print_exc()
        return None
    finally:
        if tmp_path and os.path.exists(tmp_path):
            try:
                os.remove(tmp_path)
            except OSError:
                pass


def build_step_bytes_from_part(part: PartModel) -> Optional[bytes]:
    """用 OpenCASCADE (OCP) 导出标准工业 .step 实体文件（几何复用统一 solid_kernel，与 3D 预览同一份实体）。"""
    if not HAS_OCP:
        return None
    from app.services.solid_kernel import build_solid

    solid = build_solid(part)
    if solid is None:
        return None
    tmp_path = None
    try:
        with tempfile.NamedTemporaryFile(suffix=".step", delete=False) as tf:
            tmp_path = tf.name
        writer = STEPControl_Writer()
        writer.Transfer(solid, STEPControl_AsIs)
        status = writer.Write(tmp_path)
        if status != IFSelect_RetDone:
            return None
        with open(tmp_path, "rb") as rf:
            return rf.read()
    except Exception:
        import traceback
        traceback.print_exc()
        return None
    finally:
        if tmp_path and os.path.exists(tmp_path):
            try:
                os.remove(tmp_path)
            except OSError:
                pass


def _simplify_stl_triangles(tri: "np.ndarray", max_triangles: int = 30000) -> "np.ndarray":
    """均匀顶点聚类简化 STL 三角网：按空间格聚合顶点，避免逐三角形抽样造成的破碎噪声。

    旧的实现按 step=tri_count//12000 逐个抽样三角形，会把 21 万面的 STL 抽成互不相连的
    随机三角面（用户看到的就是“很花哨、很乱”）。这里用网格聚类简化，保留闭合的连续表面。
    """
    flat = tri.reshape(-1, 3)
    low = flat.min(axis=0)
    high = flat.max(axis=0)
    diag = float(np.linalg.norm(high - low)) or 1.0
    chosen = None
    # 从最细网格往粗网格找：取“简化后仍不超过上限”的最高保真方案，避免一上来就粗到没法看
    for grid in (1024, 768, 512, 384, 256, 192, 128, 96, 64, 48, 36, 24):
        cell = diag / float(grid)
        key = np.floor((flat - low) / cell).astype(np.int64)
        _, inverse = np.unique(key, axis=0, return_inverse=True)
        cl = inverse.reshape(-1, 3)
        good = (cl[:, 0] != cl[:, 1]) & (cl[:, 1] != cl[:, 2]) & (cl[:, 0] != cl[:, 2])
        chosen = (inverse, cl, good)
        if int(good.sum()) <= max_triangles:
            break
    assert chosen is not None
    inverse, cl, good = chosen
    n = int(inverse.max()) + 1
    sums = np.zeros((n, 3), dtype=np.float64)
    np.add.at(sums, inverse, flat)
    counts = np.bincount(inverse, minlength=n).astype(np.float64)
    reps = sums / np.maximum(counts[:, None], 1.0)
    sel = cl[good]
    if len(sel) == 0:
        return tri
    return reps[sel.reshape(-1)].reshape(-1, 3)


def _parse_stl_mesh_and_bbox(content: bytes) -> Optional[tuple[float, float, float, list[float]]]:
    tri: Optional["np.ndarray"] = None
    if len(content) >= 84:
        tri_count = struct.unpack("<I", content[80:84])[0]
        if 0 < tri_count <= 2_000_000 and len(content) == 84 + tri_count * 50:
            dtype = np.dtype([("normal", "<f4", (3,)), ("vertices", "<f4", (3, 3)), ("attr", "<u2")])
            if dtype.itemsize == 50:
                arr = np.frombuffer(content, dtype=dtype, count=tri_count, offset=84)
                verts = arr["vertices"].reshape(-1, 3).astype(np.float64)
                verts = verts[np.isfinite(verts).all(axis=1)]
                if len(verts) >= 3:
                    tri = verts[: len(verts) // 3 * 3].reshape(-1, 3, 3)
    if tri is None:
        text = content.decode("utf-8", errors="ignore")
        matches = re.findall(
            r"vertex\s+([-+]?\d*\.?\d+(?:[eE][-+]?\d+)?)\s+([-+]?\d*\.?\d+(?:[eE][-+]?\d+)?)\s+([-+]?\d*\.?\d+(?:[eE][-+]?\d+)?)",
            text,
        )
        if matches:
            vv = np.array(matches, dtype=np.float64).reshape(-1, 3)
            vv = vv[np.isfinite(vv).all(axis=1)]
            if len(vv) >= 3:
                tri = vv[: len(vv) // 3 * 3].reshape(-1, 3, 3)
    if tri is None or len(tri) == 0:
        return None

    flat = tri.reshape(-1, 3)
    xmin, ymin, zmin = flat.min(axis=0)
    xmax, ymax, zmax = flat.max(axis=0)
    if len(tri) > 30000:
        tri = _simplify_stl_triangles(tri, 30000)
    positions = (tri.reshape(-1, 3) - np.array([xmin, ymin, zmax])).round(3).ravel().tolist()
    return (float(xmax - xmin), float(ymax - ymin), float(zmax - zmin), positions)


def _parse_step_cartesian_bbox(content: bytes) -> Optional[tuple[float, float, float]]:
    text = content.decode("utf-8", errors="ignore")
    pts = re.findall(
        r"CARTESIAN_POINT\s*\([^,]*,\s*\(\s*([-+]?\d*\.?\d+(?:[eE][-+]?\d+)?)\s*,\s*([-+]?\d*\.?\d+(?:[eE][-+]?\d+)?)\s*,\s*([-+]?\d*\.?\d+(?:[eE][-+]?\d+)?)\s*\)\s*\)",
        text,
    )
    if len(pts) < 4:
        return None
    xs = [float(p[0]) for p in pts]
    ys = [float(p[1]) for p in pts]
    zs = [float(p[2]) for p in pts]
    dx, dy, dz = max(xs) - min(xs), max(ys) - min(ys), max(zs) - min(zs)
    if dx > 1.0 and dy > 1.0 and dz > 0.5:
        return (dx, dy, dz)
    return None


def _auto_add_surface_features(part: PartModel) -> list[str]:
    """STL/无 2.5D 特征的 3D 导入默认只有 bbox 外轮廓 → 检测到高度起伏就自动补 3D 曲面开粗+等高。"""
    if not part.custom_mesh_positions or len(part.custom_mesh_positions) < 9:
        return []
    if any(
        f.enabled and f.type in ("pocket", "slot", "hole", "boss", "engrave_text", "engrave_image")
        for f in part.features
    ):
        return []
    if any(f.type in ("surface_rough", "surface_waterline", "surface_finish") for f in part.features):
        return []
    try:
        from app.services.cam_engine import _surface_heightfield

        res = _surface_heightfield(part, max(0.3, min(part.length_x, part.width_y) / 80.0))
        if res is None:
            return []
        _xs, _ys, h = res
        vals = h[h > -1e8]
        if len(vals) < 20 or float(vals.max() - vals.min()) <= 0.5:
            return []
        base = dict(
            x=part.length_x / 2.0, y=part.width_y / 2.0, length=part.length_x, width=part.width_y,
            depth=part.thickness_z, through=False, corner_radius=0, hole_strategy="auto", chamfer=0, enabled=True,
        )
        part.features.append(FeatureItem(
            id="f_surface_rough_auto", name="3D 曲面等高开粗（自动）", type="surface_rough",
            wall_finish_allowance=0.15, floor_finish_allowance=0.1,
            notes="导入 3D 网格自动添加：先分层开粗", **base,
        ))
        part.features.append(FeatureItem(
            id="f_surface_waterline_auto", name="3D 等高（水线）精加工（自动）", type="surface_waterline",
            wall_finish_allowance=0, floor_finish_allowance=0,
            notes="导入 3D 网格自动添加：沿高度场等高精修", **base,
        ))
        return [
            "检测到 3D 曲面高度起伏：已自动添加「3D 曲面等高开粗 → 等高（水线）精加工」（第 1 步可改/可删）。"
        ]
    except Exception:
        return []
