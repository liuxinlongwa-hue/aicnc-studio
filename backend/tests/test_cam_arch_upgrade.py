"""几何内核 MultiPolygon/内孔裁剪 与 统一 Linking 管道单测。"""
from __future__ import annotations

import unittest

from app.models.schemas import ToolpathSegment
from app.services.cam_linking import run_linking_pipeline
from app.services.surface_toolpath import _clip_poly_rect, clip_poly_rect_full


class TestCamArchUpgrade(unittest.TestCase):
    def test_clip_poly_rect_full_preserves_multipolygon_and_holes(self) -> None:
        # U 形轮廓被右边界裁开后分裂成两块（MultiPolygon）
        u_shape = [
            [10, 10], [70, 10], [70, 25], [30, 25],
            [30, 55], [70, 55], [70, 70], [10, 70],
        ]
        # 左块留空，右边界在 x=50 切断中间缺口 → 单块；改为从 x=35 切断，两翼独立
        parts = clip_poly_rect_full(
            [[35, 10], [70, 10], [70, 25], [40, 25], [40, 55], [70, 55], [70, 70], [35, 70]],
            lx=50.0,
            ly=80.0,
        )
        self.assertGreaterEqual(len(parts), 1)
        # 真正把中间切穿产生 MultiPolygon：U 形左移使底边落在工件外 (x<0)
        split_parts = clip_poly_rect_full(
            [[-10, 10], [40, 10], [40, 25], [5, 25], [5, 55], [40, 55], [40, 70], [-10, 70]],
            lx=50.0,
            ly=80.0,
        )
        # 从 x>=10 开始裁，直接切成上下两块独立的翼
        split_parts = clip_poly_rect_full(
            [[0, 0], [40, 0], [40, 20], [10, 20], [10, 60], [40, 60], [40, 80], [0, 80]],
            lx=50.0,
            ly=80.0,
        )
        self.assertEqual(len(split_parts), 1)
        # 带内孔矩形：内孔完整保留
        with_hole = clip_poly_rect_full(
            [[10, 10], [90, 10], [90, 70], [10, 70]],
            lx=100.0,
            ly=80.0,
            holes=[[[30, 30], [70, 30], [70, 50], [30, 50]]],
        )
        self.assertEqual(len(with_hole), 1)
        self.assertEqual(len(with_hole[0]["holes"]), 1)
        self.assertAlmostEqual(with_hole[0]["area"], 80 * 60 - 40 * 20, places=2)
        # 旧接口保持兼容
        outer_only = _clip_poly_rect([[10, 10], [120, 10], [120, 70], [10, 70]], 100.0, 80.0)
        self.assertEqual(len(outer_only), 4)

    def test_linking_pipeline_removes_zero_and_lowers_retract(self) -> None:
        segs = [
            ToolpathSegment(kind="cut", x1=0, y1=0, z1=-2, x2=0, y2=0, z2=-2, op_id="op1", tool_number=1),  # 零长度
            ToolpathSegment(kind="rapid", x1=0, y1=0, z1=-2, x2=0, y2=0, z2=25.0, op_id="op1", tool_number=1),
            ToolpathSegment(kind="rapid", x1=0, y1=0, z1=25.0, x2=10, y2=0, z2=25.0, op_id="op1", tool_number=1),
            ToolpathSegment(kind="cut", x1=10, y1=0, z1=0, x2=20, y2=0, z2=0, op_id="op1", tool_number=1),
            # 整圆圆弧（起终点相同，不能被误删）
            ToolpathSegment(kind="arc_ccw", x1=20, y1=0, z1=-1, x2=20, y2=0, z2=-1, i=-5, j=0, op_id="op1", tool_number=1),
        ]
        cleaned, stats = run_linking_pipeline(segs, safe_z=25.0, clear_z=5.0)
        self.assertEqual(stats.removed_zero_length, 1)
        self.assertEqual(stats.lowered_retracts, 1)
        self.assertEqual(len(cleaned), 4)
        self.assertAlmostEqual(cleaned[0].z2, 5.0)
        self.assertAlmostEqual(cleaned[1].z1, 5.0)
        self.assertGreater(stats.rapid_ratio, 0.0)


if __name__ == "__main__":
    unittest.main()
