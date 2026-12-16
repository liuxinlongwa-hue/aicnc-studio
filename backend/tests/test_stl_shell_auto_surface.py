"""STL 外壳导入：高度场有起伏 → 自动补 3D 曲面开粗/等高，不再只有 bbox 洗边刀路。"""
from __future__ import annotations

import struct
import unittest

from fastapi.testclient import TestClient

from app.main import app
from app.services.step_parser import parse_uploaded_3d_model


def _shell_stl() -> bytes:
    """开口外壳 60×40×20，壁厚3，底厚3：顶视外轮廓是矩形，但高度场有 3→20 的起伏。"""
    x0, x1, y0, y1 = 0, 60, 0, 40
    ix0, ix1, iy0, iy1 = 3, 57, 3, 37
    z0, z1, fz = 0, 20, 3
    quads = [
        ((x0, y0, z0), (x1, y0, z0), (x1, y1, z0), (x0, y1, z0)),
        ((x0, y0, z0), (x0, y0, z1), (x1, y0, z1), (x1, y0, z0)),
        ((x1, y0, z0), (x1, y0, z1), (x1, y1, z1), (x1, y1, z0)),
        ((x1, y1, z0), (x1, y1, z1), (x0, y1, z1), (x0, y1, z0)),
        ((x0, y1, z0), (x0, y1, z1), (x0, y0, z1), (x0, y0, z0)),
        ((ix0, iy0, fz), (ix1, iy0, fz), (ix1, iy1, fz), (ix0, iy1, fz)),
        ((ix0, iy0, fz), (ix0, iy0, z1), (ix1, iy0, z1), (ix1, iy0, fz)),
        ((ix1, iy0, fz), (ix1, iy0, z1), (ix1, iy1, z1), (ix1, iy1, fz)),
        ((ix1, iy1, fz), (ix1, iy1, z1), (ix0, iy1, z1), (ix0, iy1, fz)),
        ((ix0, iy1, fz), (ix0, iy1, z1), (ix0, iy0, z1), (ix0, iy0, fz)),
        ((x0, y0, z1), (x1, y0, z1), (x1, iy0, z1), (x0, iy0, z1)),
        ((x0, iy1, z1), (x1, iy1, z1), (x1, y1, z1), (x0, y1, z1)),
        ((x0, iy0, z1), (ix0, iy0, z1), (ix0, iy1, z1), (x0, iy1, z1)),
        ((ix1, iy0, z1), (x1, iy0, z1), (x1, iy1, z1), (ix1, iy1, z1)),
    ]
    tris = []
    for a, b, c, d in quads:
        tris += [(a, b, c), (a, c, d)]
    out = bytearray(80) + struct.pack("<I", len(tris))
    for tri in tris:
        out += struct.pack("<3f", 0, 0, 0)
        for p in tri:
            out += struct.pack("<3f", *p)
        out += struct.pack("<H", 0)
    return bytes(out)


def _flat_box_stl() -> bytes:
    lx, ly, lz = 44.0, 33.0, 12.0
    faces = [
        [(0, 0, 0), (lx, 0, 0), (lx, ly, 0), (0, ly, 0)],
        [(0, 0, lz), (lx, 0, lz), (lx, ly, lz), (0, ly, lz)],
        [(0, 0, 0), (0, ly, 0), (0, ly, lz), (0, 0, lz)],
        [(lx, 0, 0), (lx, 0, lz), (lx, ly, lz), (lx, ly, 0)],
        [(0, 0, 0), (0, 0, lz), (lx, 0, lz), (lx, 0, 0)],
        [(0, ly, 0), (lx, ly, 0), (lx, ly, lz), (0, ly, lz)],
    ]
    tris = []
    for f in faces:
        tris += [(f[0], f[1], f[2]), (f[0], f[2], f[3])]
    out = bytearray(80) + struct.pack("<I", len(tris))
    for tri in tris:
        out += struct.pack("<3f", 0, 0, 0)
        for p in tri:
            out += struct.pack("<3f", *p)
        out += struct.pack("<H", 0)
    return bytes(out)


class TestStlShellAutoSurface(unittest.TestCase):
    def test_shell_stl_auto_adds_surface_rough_and_waterline(self) -> None:
        part, notes = parse_uploaded_3d_model("shell.stl", _shell_stl())
        types = [f.type for f in part.features]
        self.assertIn("surface_rough", types, "有高度起伏的 STL 外壳应自动加 3D 曲面开粗")
        self.assertIn("surface_waterline", types)
        self.assertTrue(any("自动添加" in n for n in notes))
        res = TestClient(app).post("/api/plan", json={
            "part": part.model_dump(), "machine_id": "mitsubishi_m70_manual", "include_flip_setup": False,
        }).json()
        ops = [o["op_type"] for o in res["operations"]]
        self.assertIn("surface_rough", ops)
        self.assertIn("surface_waterline", ops)
        self.assertTrue(res["can_export"])
        # 自动 3D 曲面默认步距必须足够粗：不能生成 6 万段 / 13MB 把浏览器拖死
        self.assertLessEqual(len(res["toolpath_segments"]), 15000)
        rough = next(o for o in res["operations"] if o["op_type"] == "surface_rough")
        water = next(o for o in res["operations"] if o["op_type"] == "surface_waterline")
        self.assertGreaterEqual(rough["step_down"], 2.0)
        self.assertGreaterEqual(rough["step_over"], 2.0)
        self.assertGreaterEqual(water["step_down"], 1.0)

    def test_flat_box_stl_does_not_add_surface_ops(self) -> None:
        # 平顶盒子的高度场是平的 → 不需要 3D 曲面开粗，避免默认刀路暴增
        part, notes = parse_uploaded_3d_model("box.stl", _flat_box_stl())
        types = [f.type for f in part.features]
        self.assertNotIn("surface_rough", types)
        self.assertNotIn("surface_waterline", types)
        self.assertFalse(any("自动添加" in n for n in notes))


if __name__ == "__main__":
    unittest.main()
