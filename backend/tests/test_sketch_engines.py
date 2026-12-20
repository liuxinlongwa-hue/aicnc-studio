"""SolveSpace 约束求解内核与 ezdxf 导入/导出单测。"""
from __future__ import annotations

import unittest

from fastapi.testclient import TestClient

from app.main import app
from app.models.schemas import PartModel, SketchConstraint, SketchEntity
from app.services.dxf_io import export_sketch_to_dxf_bytes, import_dxf_bytes_to_sketch
from app.services.sketch_solver import solve_sketch_constraints


def _empty_part(entities: list[SketchEntity], constraints: list[SketchConstraint] | None = None) -> PartModel:
    return PartModel(
        id="p_sk_eng",
        name="草图底座测试",
        source="preset",
        length_x=100,
        width_y=80,
        thickness_z=10,
        stock_x=104,
        stock_y=84,
        stock_z=11,
        stock_top_allowance=1,
        origin_mode="top_center",
        material_id="al_6061",
        has_body=True,
        has_stock=True,
        sketch_entities=entities,
        sketch_constraints=constraints or [],
    )


class TestSketchEngines(unittest.TestCase):
    def test_solvespace_coupled_constraints_converge(self) -> None:
        part = _empty_part(
            entities=[
                SketchEntity(id="l1", kind="line", x1=0, y1=0, x2=20, y2=0),
                SketchEntity(id="l2", kind="line", x1=21, y1=2, x2=25, y2=18),
            ],
            constraints=[
                SketchConstraint(id="c1", kind="fix", a="l1"),
                SketchConstraint(id="c3", kind="coincident", a="l1", b="l2"),
                SketchConstraint(id="c4", kind="perpendicular", a="l1", b="l2"),
            ],
        )
        solved, notes = solve_sketch_constraints(part)
        l1 = next(e for e in solved.sketch_entities if e.id == "l1")
        l2 = next(e for e in solved.sketch_entities if e.id == "l2")
        self.assertAlmostEqual(l1.y1, l1.y2, places=3)
        self.assertAlmostEqual(l2.x1, l2.x2, places=3)  # 与水平线垂直 → 竖直线
        self.assertAlmostEqual(l2.x1, l1.x2, places=3)  # 端点重合
        self.assertTrue(any("SolveSpace" in n for n in notes))

    def test_dxf_export_and_import_roundtrip_api(self) -> None:
        part = _empty_part(
            entities=[
                SketchEntity(id="l1", kind="line", x1=0, y1=0, x2=50, y2=0),
                SketchEntity(id="c1", kind="circle", cx=25, cy=20, radius=8, diameter=16),
                SketchEntity(id="a1", kind="arc", cx=25, cy=20, radius=12, x1=37, y1=20, x2=25, y2=32),
            ]
        )
        dxf_bytes = export_sketch_to_dxf_bytes(part)
        self.assertIn(b"SECTION", dxf_bytes)
        ents, meta = import_dxf_bytes_to_sketch(dxf_bytes)
        self.assertEqual(meta["total"], 3)
        kinds = sorted(e.kind for e in ents)
        self.assertEqual(kinds, ["arc", "circle", "line"])

        # API 端到端往返
        client = TestClient(app)
        r_exp = client.post("/api/sketch/export-dxf", json=part.model_dump())
        self.assertEqual(r_exp.status_code, 200)
        r_imp = client.post(
            "/api/sketch/import-dxf",
            files={"file": ("test.dxf", r_exp.content, "application/dxf")},
        )
        self.assertEqual(r_imp.status_code, 200)
        self.assertEqual(r_imp.json()["meta"]["total"], 3)


if __name__ == "__main__":
    unittest.main()
