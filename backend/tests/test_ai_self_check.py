import unittest

from app.models.schemas import PartModel, FeatureItem
from app.services.cad_compiler import verify_and_repair_part_consistency
from app.services.ai_service import self_check_part_against_prompt

PROMPT = '做一块42步进电机固定板，4个Ø3.3孔按31×31方阵'


def _row_holes_part() -> PartModel:
    p = PartModel(
        id='p', name='t', source='image_ai', part_shape='rectangular', length_x=46, width_y=46,
        thickness_z=5, has_body=True, has_stock=True, stock_shape='rectangular', stock_x=50,
        stock_y=50, stock_z=6.5, stock_top_allowance=1, origin_mode='top_center',
        material_id='a3_steel', dimensions_verified=True, features=[],
    )
    for i, x in enumerate([10, 18, 28, 36]):
        p.features.append(FeatureItem(
            id=f'h{i}', name=f'孔{i}', type='hole', x=x, y=23, diameter=3.3, depth=5, through=True,
            corner_radius=0, hole_strategy='auto', wall_finish_allowance=0, floor_finish_allowance=0,
            chamfer=0, enabled=True, notes='',
        ))
    return p


class TestAiSelfCheck(unittest.TestCase):
    def test_detects_collinear_holes(self) -> None:
        issues = self_check_part_against_prompt(_row_holes_part(), PROMPT)
        self.assertTrue(any('一条线' in s for s in issues), issues)

    def test_repair_makes_31x31_square(self) -> None:
        p2, repairs = verify_and_repair_part_consistency(_row_holes_part(), '', PROMPT)
        self.assertTrue(any('方阵' in r for r in repairs), repairs)
        holes = [f for f in p2.features if f.type == 'hole']
        xs = sorted({round(h.x, 1) for h in holes})
        ys = sorted({round(h.y, 1) for h in holes})
        self.assertEqual(len(xs), 2)
        self.assertEqual(len(ys), 2)
        self.assertAlmostEqual(xs[1] - xs[0], 31.0, delta=0.2)
        self.assertAlmostEqual(ys[1] - ys[0], 31.0, delta=0.2)
        self.assertEqual(self_check_part_against_prompt(p2, PROMPT), [])

    def test_good_square_passes(self) -> None:
        good = _row_holes_part()
        for h, (x, y) in zip([f for f in good.features if f.type == 'hole'],
                             [(7.5, 7.5), (38.5, 7.5), (7.5, 38.5), (38.5, 38.5)]):
            h.x, h.y = x, y
        self.assertEqual(self_check_part_against_prompt(good, PROMPT), [])


if __name__ == '__main__':
    unittest.main()
