"""2D 草图 DXF 导入/导出服务（基于工业标准 ezdxf）。

支持：
- export_sketch_to_dxf_bytes：将 SketchEntity（line/centerline/circle/arc/rect/polygon）导出为标准 R2010 .dxf
- import_dxf_bytes_to_sketch：从上传的 .dxf 解析 LINE / CIRCLE / ARC / LWPOLYLINE 为 SketchEntity 列表
"""
from __future__ import annotations

import io
import math
from typing import Any

import ezdxf

from app.models.schemas import PartModel, SketchEntity


def export_sketch_to_dxf_bytes(part: PartModel) -> bytes:
    """将当前零件的 2D 草图图元导出为标准 DXF (R2010) 字节流。"""
    doc = ezdxf.new("R2010")
    msp = doc.modelspace()

    for ent in part.sketch_entities or []:
        k = ent.kind
        if k in ("line", "centerline") and ent.x1 is not None and ent.y1 is not None and ent.x2 is not None and ent.y2 is not None:
            attribs = {"layer": "CENTERLINE" if k == "centerline" else "SKETCH"}
            msp.add_line((float(ent.x1), float(ent.y1)), (float(ent.x2), float(ent.y2)), dxfattribs=attribs)
        elif k == "circle" and ent.cx is not None and ent.cy is not None:
            r = float(ent.radius if ent.radius is not None else (ent.diameter or 2.0) / 2.0)
            if r > 1e-4:
                msp.add_circle((float(ent.cx), float(ent.cy)), r, dxfattribs={"layer": "SKETCH"})
        elif k == "arc" and ent.cx is not None and ent.cy is not None:
            r = float(ent.radius if ent.radius is not None else (ent.diameter or 2.0) / 2.0)
            a0 = math.degrees(math.atan2(float(ent.y1) - float(ent.cy), float(ent.x1) - float(ent.cx))) if (ent.x1 is not None and ent.y1 is not None) else 0.0
            a1 = math.degrees(math.atan2(float(ent.y2) - float(ent.cy), float(ent.x2) - float(ent.cx))) if (ent.x2 is not None and ent.y2 is not None) else 180.0
            if r > 1e-4:
                msp.add_arc((float(ent.cx), float(ent.cy)), r, a0, a1, dxfattribs={"layer": "SKETCH"})
        elif k == "rect" and ent.cx is not None and ent.cy is not None and ent.width and ent.height:
            hw = float(ent.width) / 2.0
            hh = float(ent.height) / 2.0
            pts = [
                (ent.cx - hw, ent.cy - hh),
                (ent.cx + hw, ent.cy - hh),
                (ent.cx + hw, ent.cy + hh),
                (ent.cx - hw, ent.cy + hh),
            ]
            msp.add_lwpolyline(pts, close=True, dxfattribs={"layer": "SKETCH"})
        elif ent.points and len(ent.points) >= 2:
            pts = [(float(p[0]), float(p[1])) for p in ent.points if len(p) >= 2]
            if len(pts) >= 2:
                msp.add_lwpolyline(pts, close=(k == "polygon"), dxfattribs={"layer": "SKETCH"})

    buf = io.StringIO()
    doc.write(buf)
    return buf.getvalue().encode("utf-8")


def import_dxf_bytes_to_sketch(data: bytes) -> tuple[list[SketchEntity], dict[str, Any]]:
    """解析上传的 DXF 文件为标准 SketchEntity 列表。"""
    text = data.decode("utf-8", errors="ignore")
    doc = ezdxf.read(io.StringIO(text))
    msp = doc.modelspace()

    entities: list[SketchEntity] = []
    counts: dict[str, int] = {"line": 0, "circle": 0, "arc": 0, "polyline": 0}
    idx = 0

    for e in msp:
        dxftype = e.dxftype()
        if dxftype == "LINE":
            idx += 1
            s, t = e.dxf.start, e.dxf.end
            entities.append(
                SketchEntity(
                    id=f"dxf_l_{idx}",
                    kind="line",
                    x1=round(float(s.x), 3),
                    y1=round(float(s.y), 3),
                    x2=round(float(t.x), 3),
                    y2=round(float(t.y), 3),
                )
            )
            counts["line"] += 1
        elif dxftype == "CIRCLE":
            idx += 1
            c = e.dxf.center
            r = round(float(e.dxf.radius), 3)
            entities.append(
                SketchEntity(
                    id=f"dxf_c_{idx}",
                    kind="circle",
                    cx=round(float(c.x), 3),
                    cy=round(float(c.y), 3),
                    radius=r,
                    diameter=round(r * 2.0, 3),
                )
            )
            counts["circle"] += 1
        elif dxftype == "ARC":
            idx += 1
            c = e.dxf.center
            r = float(e.dxf.radius)
            a0 = math.radians(float(e.dxf.start_angle))
            a1 = math.radians(float(e.dxf.end_angle))
            entities.append(
                SketchEntity(
                    id=f"dxf_a_{idx}",
                    kind="arc",
                    cx=round(float(c.x), 3),
                    cy=round(float(c.y), 3),
                    radius=round(r, 3),
                    x1=round(float(c.x) + r * math.cos(a0), 3),
                    y1=round(float(c.y) + r * math.sin(a0), 3),
                    x2=round(float(c.x) + r * math.cos(a1), 3),
                    y2=round(float(c.y) + r * math.sin(a1), 3),
                )
            )
            counts["arc"] += 1
        elif dxftype == "LWPOLYLINE":
            pts = [[round(float(p[0]), 3), round(float(p[1]), 3)] for p in e.get_points("xy")]
            if len(pts) >= 2:
                idx += 1
                is_closed = bool(e.closed) or (
                    len(pts) >= 3 and math.hypot(pts[0][0] - pts[-1][0], pts[0][1] - pts[-1][1]) < 1e-3
                )
                entities.append(
                    SketchEntity(
                        id=f"dxf_p_{idx}",
                        kind="polygon" if is_closed else "line",
                        points=pts,
                    )
                )
                counts["polyline"] += 1

    return entities, {"total": len(entities), "counts": counts}
