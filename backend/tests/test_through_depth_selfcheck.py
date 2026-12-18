import unittest
from types import SimpleNamespace

from app.models.schemas import PartModel
from app.services.gcode_linter import through_depth_violations


def _part():
    return PartModel(
        id='p', name='t', source='preset', part_shape='rectangular', length_x=45, width_y=58,
        thickness_z=5, has_body=True, has_stock=False, stock_x=45, stock_y=58, stock_z=5,
        stock_top_allowance=0, origin_mode='top_center', material_id='a3_steel',
        dimensions_verified=True,
        features=[{'id': 'f_c', 'name': '中心孔 Ø22 通', 'type': 'hole', 'x': 22.5, 'y': 29,
                   'diameter': 22, 'depth': 5, 'through': True, 'hole_strategy': 'helical_bore',
                   'enabled': True}],
    )


def _seg(kind, z1, z2):
    return SimpleNamespace(kind=kind, z1=z1, z2=z2, op_id='o1')


class TestThroughDepthSelfCheck(unittest.TestCase):
    def test_deep_enough_passes(self) -> None:
        ops = [SimpleNamespace(id='o1', feature_id='f_c')]
        segs = [_seg('cut', -6.2, -6.2)]
        self.assertEqual(through_depth_violations(_part(), ops, segs), [])

    def test_shallow_cut_is_flagged(self) -> None:
        ops = [SimpleNamespace(id='o1', feature_id='f_c')]
        segs = [_seg('cut', -3.2, -3.2)]
        bad = through_depth_violations(_part(), ops, segs)
        self.assertEqual(len(bad), 1)
        self.assertIn('中心孔', bad[0])

    def test_rapid_retract_does_not_count_as_cut(self) -> None:
        ops = [SimpleNamespace(id='o1', feature_id='f_c')]
        segs = [_seg('cut', -3.2, -3.2), _seg('rapid', -6.2, 6.0)]
        self.assertEqual(len(through_depth_violations(_part(), ops, segs)), 1)


if __name__ == '__main__':
    unittest.main()
