"""测试正反面（底面）孔口倒角全链路与智能工程澄清协议。"""

import unittest

from app.models.schemas import FeatureItem, PartModel
from app.services.ai_dsl import apply_ai_dsl_ops
from app.services.ai_geometry_guard import (
    _detect_prompt_ambiguity,
    self_check_part_against_prompt,
)
from app.services.cad_compiler import (
    apply_atomic_operations,
    verify_and_repair_part_consistency,
)
from app.services.solid_kernel import HAS_OCP, solid_stats


def _make_five_hole_plate(through: bool = True, depth: float = 20.0) -> PartModel:
    holes = [
        FeatureItem(
            id=f"h_{i}",
            name=f"圆孔 #{i}",
            type="hole",
            x=20.0 + i * 20.0,
            y=40.0,
            diameter=10.0,
            depth=depth,
            through=through,
        )
        for i in range(1, 6)
    ]
    return PartModel(
        id="p_test_5h",
        name="5孔测试板",
        length_x=140.0,
        width_y=80.0,
        thickness_z=20.0,
        features=holes,
    )


class TestBottomChamferAndClarify(unittest.TestCase):
    def test_self_check_flags_missing_bottom_chamfer(self) -> None:
        part = _make_five_hole_plate(through=True, depth=20.0)
        for f in part.features:
            f.chamfer = 1.0  # 仅正面倒角，反面未倒
        issues = self_check_part_against_prompt(part, "把这5个孔正反面都倒角1mm")
        self.assertTrue(any("底面" in i or "bottom_chamfer" in i for i in issues))

        # 补齐底面倒角后，自检通过
        for f in part.features:
            f.bottom_chamfer = 1.0
        issues_after = self_check_part_against_prompt(part, "把这5个孔正反面都倒角1mm")
        self.assertEqual(issues_after, [])

    def test_verify_and_repair_syncs_bottom_chamfer_for_through_holes(self) -> None:
        part = _make_five_hole_plate(through=True, depth=20.0)
        for f in part.features:
            f.chamfer = 1.0
        repaired, notes = verify_and_repair_part_consistency(
            part,
            summary="5个孔正反面倒角1mm",
            user_prompt="把这5个孔正反面都倒角",
        )
        self.assertTrue(all(f.bottom_chamfer == 1.0 for f in repaired.features))
        self.assertTrue(any("底面" in n for n in notes))

    def test_atomic_op_and_dsl_support_bottom_chamfer(self) -> None:
        part = _make_five_hole_plate(through=True, depth=20.0)
        p1, _ = apply_atomic_operations(
            part,
            [{"op": "update_feature", "feature_type": "hole", "chamfer": 1.0, "bottom_chamfer": 1.0}],
        )
        self.assertTrue(all(f.chamfer == 1.0 and f.bottom_chamfer == 1.0 for f in p1.features))

        p2, _, errs, _ = apply_ai_dsl_ops(
            part,
            [{"op": "modify_feature", "feature_type": "hole", "chamfer": 0.5, "bottom_chamfer": 0.5}],
        )
        self.assertEqual(errs, [])
        self.assertTrue(all(f.chamfer == 0.5 and f.bottom_chamfer == 0.5 for f in p2.features))

    def test_clarification_triggers_on_unspecified_bevel_and_blind_conflict(self) -> None:
        # 1) 用户只说“正反面都倒角”没说尺寸与斜角/圆角 → 主动给 3 个选项
        part_thru = _make_five_hole_plate(through=True, depth=20.0)
        c1 = _detect_prompt_ambiguity("圆孔的话也倒角，正反面都倒，把这5个孔正反面都倒角", part_thru)
        self.assertIsNotNone(c1)
        assert c1 is not None
        self.assertGreaterEqual(len(c1.options), 3)

        # 2) 全盲孔却要求正反面倒角 → 主动提醒冲突并给选项
        part_blind = _make_five_hole_plate(through=False, depth=10.0)
        c2 = _detect_prompt_ambiguity("把这5个孔正反面都倒角 C1", part_blind)
        self.assertIsNotNone(c2)
        assert c2 is not None
        self.assertIn("盲孔", c2.question)
        self.assertGreaterEqual(len(c2.options), 2)

        # 3) 用户点了澄清选项后（含“明确按”）直接放行，不再重复追问
        c3 = _detect_prompt_ambiguity(c1.options[0].resolved_prompt, part_thru)
        self.assertIsNone(c3)

    def test_clarification_triggers_on_hole_missing_depth_or_through(self) -> None:
        part = _make_five_hole_plate(through=True, depth=20.0)
        c = _detect_prompt_ambiguity("在中间再打2个Ø8的孔", part)
        self.assertIsNotNone(c)
        assert c is not None
        self.assertGreaterEqual(len(c.options), 2)

        # 明确说了通孔就不追问
        c_ok = _detect_prompt_ambiguity("在中间再打2个Ø8通孔", part)
        self.assertIsNone(c_ok)

    def test_solid_kernel_builds_both_top_and_bottom_hole_chamfer(self) -> None:
        if not HAS_OCP:
            self.skipTest("OpenCASCADE (OCP) 不可用")
        p_top = _make_five_hole_plate(through=True, depth=20.0)
        p_top.features = p_top.features[:1]
        p_top.features[0].chamfer = 1.0
        s_top = solid_stats(p_top)

        p_both = _make_five_hole_plate(through=True, depth=20.0)
        p_both.features = p_both.features[:1]
        p_both.features[0].chamfer = 1.0
        p_both.features[0].bottom_chamfer = 1.0
        s_both = solid_stats(p_both)

        self.assertTrue(s_top.get("valid"))
        self.assertTrue(s_both.get("valid"))
        # 正反面都倒角会比只倒正面多切掉一圈底面斜角体积，且多出底面圆锥面
        self.assertLess(s_both["volume_mm3"], s_top["volume_mm3"])
        self.assertGreater(s_both["faces"], s_top["faces"])


if __name__ == "__main__":
    unittest.main()
