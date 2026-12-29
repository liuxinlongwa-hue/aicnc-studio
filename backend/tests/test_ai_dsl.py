"""AI 增量操作 DSL 执行与错误校验单测。"""
from __future__ import annotations

import unittest

from app.services.ai_dsl import apply_ai_dsl_ops


class TestAIDsl(unittest.TestCase):
    def test_build_plate_and_patterns_without_full_json(self) -> None:
        part, notes, errors, overrides = apply_ai_dsl_ops(
            None,
            [
                {"op": "create_plate", "length_x": 120, "width_y": 80, "thickness_z": 12, "material_id": "al_6061"},
                {"op": "add_hole_pattern", "pattern": "rectangular", "nx": 2, "ny": 2, "dx": 80, "dy": 40, "diameter": 6.0, "through": True, "name": "安装孔"},
                {"op": "add_hole_pattern", "pattern": "circular", "count": 4, "bcd": 30, "diameter": 4.0, "depth": 8.0, "name": "分度孔"},
                {"op": "add_pocket", "x": 60, "y": 40, "length": 20, "width": 16, "depth": 5, "corner_radius": 3},
                {"op": "add_slot", "x": 60, "y": 15, "length": 30, "width": 6, "depth": 4},
                {"op": "set_cam_override", "feature_id": "f_dsl_pk_1", "pocket_strategy": "adaptive"},
            ],
        )
        self.assertEqual(errors, [])
        self.assertTrue(part.has_body)
        self.assertEqual(part.material_id, "al_6061")
        self.assertEqual(len(part.features), 10)  # 4 rect + 4 circ + 1 pocket + 1 slot
        self.assertEqual(len(overrides), 1)
        self.assertTrue(notes)

    def test_incremental_modify_delete_and_structured_errors(self) -> None:
        part, _, errors, _ = apply_ai_dsl_ops(
            None,
            [
                {"op": "create_plate", "length_x": 80, "width_y": 80, "thickness_z": 10},
                {"op": "add_hole_pattern", "pattern": "single", "x": 40, "y": 40, "diameter": 10, "depth": 5},
            ],
        )
        self.assertEqual(errors, [])
        hid = part.features[0].id

        part2, notes2, errors2, _ = apply_ai_dsl_ops(
            part,
            [
                {"op": "modify_feature", "feature_id": hid, "dx": 5, "diameter": 12},
                {"op": "add_hole_pattern", "pattern": "single", "x": 2, "y": 2, "diameter": 10},  # 越界
                {"op": "delete_feature", "feature_id": "not_exist"},
            ],
        )
        self.assertEqual(part2.features[0].x, 45.0)
        self.assertEqual(part2.features[0].diameter, 12.0)
        self.assertEqual(len(errors2), 2)
        self.assertTrue(any("超出板料边界" in e for e in errors2))
        self.assertTrue(any("未找到特征" in e for e in errors2))
        self.assertTrue(notes2)

    def test_extended_primitives_boss_engrave_edges_shell_clear(self) -> None:
        part, _, errors, _ = apply_ai_dsl_ops(
            None,
            [
                {"op": "create_plate", "length_x": 100, "width_y": 80, "thickness_z": 15},
                {"op": "add_boss", "boss_shape": "circle", "diameter": 24, "depth": 6},
                {"op": "add_boss", "boss_shape": "rect", "length": 20, "width": 14, "depth": 4, "x": 25, "y": 25},
                {"op": "add_engrave_text", "text": "AICNC", "font_size": 8, "depth": 0.3},
                {"op": "set_part_edges", "edge_fillet": 3, "top_fillet": 1, "edge_chamfer": 0.5},
                {"op": "add_shell", "wall_thickness": 2.5},
            ],
        )
        self.assertEqual(errors, [])
        self.assertEqual(len(part.features), 4)
        self.assertEqual(part.edge_fillet, 3.0)
        self.assertEqual(part.top_fillet, 1.0)
        engrave = next(f for f in part.features if f.type == "engrave_text")
        self.assertEqual(engrave.engrave_text, "AICNC")
        self.assertEqual(engrave.engrave_font_size, 8.0)

        cleared, _, err_c, _ = apply_ai_dsl_ops(part, [{"op": "clear_document"}])
        self.assertEqual(err_c, [])
        self.assertFalse(cleared.has_body)
        self.assertFalse(cleared.has_stock)
        self.assertEqual(cleared.features, [])

    def test_strategy_alias_normalization_prevents_dropped_features(self) -> None:
        # 真实 DeepSeek 冒烟复现：model 返回 hole_strategy='drill' 曾导致整组 4 孔被 pydantic 丢弃
        part, _, errors, _ = apply_ai_dsl_ops(
            None,
            [
                {"op": "create_plate", "length_x": 100, "width_y": 60, "thickness_z": 10},
                {"op": "add_hole_pattern", "pattern": "rectangular", "nx": 2, "ny": 2, "dx": 76, "dy": 36, "diameter": 5, "through": True, "hole_strategy": "drill"},
                {"op": "add_slot", "length": 30, "width": 10, "depth": 4, "slot_strategy": "ramp"},
                {"op": "add_pocket", "length": 16, "width": 12, "depth": 3, "x": 50, "y": 30, "pocket_strategy": "dynamic"},
            ],
        )
        self.assertEqual(errors, [])
        self.assertEqual(len(part.features), 6)
        self.assertEqual(part.features[0].hole_strategy, "peck_drill")
        self.assertEqual(part.features[4].slot_strategy, "linear_ramp")
        self.assertEqual(part.features[5].pocket_strategy, "adaptive")

    def test_complex_3d_primitives_and_self_check_no_false_positive(self) -> None:
        from app.services.ai_geometry_guard import self_check_part_against_prompt

        part, _, errors, _ = apply_ai_dsl_ops(
            None,
            [
                {"op": "add_freeform", "outline_points": [[0, 0], [80, 0], [80, 80], [0, 80]], "thickness_z": 8},
                {"op": "add_hole_pattern", "pattern": "single", "x": 40, "y": 40, "diameter": 12, "through": True},
                {"op": "add_hole_pattern", "pattern": "circular", "count": 6, "bcd": 50, "diameter": 4, "depth": 5},
                {"op": "add_revolve", "polygon_points": [[0, 0], [10, 0], [10, 8]]},
                {"op": "add_sweep", "sweep_path": [[0, 0, 0], [20, 0, 0]], "sweep_diameter": 4},
                {"op": "add_loft", "loft_sections": [[[0, 0], [10, 0], [10, 10]], [[0, 0], [5, 0], [5, 5]]], "loft_height": 12},
            ],
        )
        self.assertEqual(errors, [])
        self.assertEqual(part.part_shape, "freeform")
        # 「1 个中心孔 + 6 个圆周孔」以及「加 16×12 型腔」都不再误报
        issues = self_check_part_against_prompt(
            part,
            "新建 80×80×8 铝板，中心 1 个 Ø12 通孔，周围圆周阵列 6 个 Ø4 盲孔，再加一个 16×12 型腔",
        )
        self.assertEqual(issues, [])

    def test_scale_part_uniformly_scales_envelope_features_and_sketches(self) -> None:
        from app.models.schemas import SketchEntity

        part, _, errors, _ = apply_ai_dsl_ops(
            None,
            [
                {"op": "create_plate", "length_x": 100, "width_y": 80, "thickness_z": 10},
                {"op": "add_hole_pattern", "pattern": "single", "x": 50, "y": 40, "diameter": 10, "depth": 6},
                {"op": "set_part_edges", "edge_fillet": 4, "top_fillet": 1},
            ],
        )
        self.assertEqual(errors, [])
        part.sketch_entities.append(SketchEntity(id="c1", kind="circle", cx=20, cy=30, radius=5, diameter=10))
        scaled, notes, err_s, _ = apply_ai_dsl_ops(part, [{"op": "scale_part", "factor": 2.0}])
        self.assertEqual(err_s, [])
        self.assertTrue(notes)
        self.assertEqual(scaled.length_x, 200.0)
        self.assertEqual(scaled.width_y, 160.0)
        self.assertEqual(scaled.thickness_z, 20.0)
        self.assertEqual(scaled.edge_fillet, 8.0)
        self.assertEqual(scaled.features[0].x, 100.0)
        self.assertEqual(scaled.features[0].diameter, 20.0)
        self.assertEqual(scaled.features[0].depth, 12.0)
        self.assertEqual(scaled.sketch_entities[0].cx, 40.0)
        self.assertEqual(scaled.sketch_entities[0].radius, 10.0)


if __name__ == "__main__":
    unittest.main()
