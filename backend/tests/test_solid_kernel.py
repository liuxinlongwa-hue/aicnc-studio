import math
import unittest

from fastapi.testclient import TestClient

from app.main import app
from app.models.schemas import PartModel
from app.services import solid_kernel as sk


def _box_part(features=None, **over) -> PartModel:
    data = dict(
        id='p', name='solid-test', source='image_ai', part_shape='rectangular',
        length_x=100.0, width_y=50.0, thickness_z=20.0, has_body=True, has_stock=True,
        stock_shape='rectangular', stock_x=104.0, stock_y=54.0, stock_z=21.5,
        stock_top_allowance=1.0, origin_mode='top_front_left', material_id='a3_steel',
        dimensions_verified=True, features=features or [],
    )
    data.update(over)
    return PartModel(**data)


@unittest.skipUnless(sk.HAS_OCP, 'OpenCASCADE (cadquery-ocp) 未安装')
class TestSolidKernel(unittest.TestCase):
    def test_plain_box_stats_exact(self) -> None:
        st = sk.solid_stats(_box_part())
        self.assertTrue(st['available'])
        self.assertTrue(st['valid'])
        self.assertAlmostEqual(st['volume_mm3'], 100 * 50 * 20, places=1)
        self.assertEqual(st['bbox'], [0.0, 0.0, -20.0, 100.0, 50.0, 0.0])
        self.assertEqual(st['solids'], 1)

    def test_hole_and_pocket_volume(self) -> None:
        feats = [
            {'id': 'h1', 'name': 'h', 'type': 'hole', 'x': 20, 'y': 25, 'diameter': 10, 'depth': 20, 'through': True, 'enabled': True},
            {'id': 'pk1', 'name': 'p', 'type': 'pocket', 'x': 60, 'y': 25, 'length': 20, 'width': 10, 'depth': 5, 'enabled': True},
        ]
        st = sk.solid_stats(_box_part(feats))
        expect = 100 * 50 * 20 - math.pi * 25 * 20 - 20 * 10 * 5
        self.assertAlmostEqual(st['volume_mm3'], expect, delta=expect * 0.01)
        self.assertTrue(st['valid'])

    def test_rounded_pocket_volume(self) -> None:
        feat = {'id': 'pk', 'name': 'p', 'type': 'pocket', 'x': 50, 'y': 25, 'length': 30, 'width': 20,
                'depth': 5, 'corner_radius': 4, 'enabled': True}
        st = sk.solid_stats(_box_part([feat]))
        expect = 100 * 50 * 20 - 5 * (30 * 20 - (4 - math.pi) * 16)
        self.assertAlmostEqual(st['volume_mm3'], expect, delta=expect * 0.002)
        self.assertTrue(st['valid'])
    def test_loft_add_valid_and_changes_volume(self) -> None:
        secs = [[[20, 20], [50, 20], [50, 40], [20, 40]], [[25, 25], [45, 25], [45, 35], [25, 35]]]
        feat = {'id': 'lf1', 'name': '放样凸台', 'type': 'loft', 'x': 35, 'y': 30, 'depth': 0,
                'through': False, 'corner_radius': 0, 'hole_strategy': 'auto', 'enabled': True,
                'loft_op': 'add', 'loft_height': 10, 'loft_sections': secs}
        st = sk.solid_stats(_box_part([feat]))
        self.assertTrue(st['available'])
        self.assertTrue(st['valid'])
        self.assertGreater(st['volume_mm3'], 100000.0)
        feat_cut = dict(feat, id='lf2', loft_op='cut')
        st2 = sk.solid_stats(_box_part([feat_cut]))
        self.assertTrue(st2['valid'])
        self.assertLess(st2['volume_mm3'], 100000.0)
    def test_sweep_add_valid_and_changes_volume(self) -> None:
        feat = {'id': 'swp1', 'name': '扫掠凸台', 'type': 'sweep', 'x': 45, 'y': 25, 'depth': 0,
                'through': False, 'corner_radius': 0, 'hole_strategy': 'auto', 'enabled': True,
                'sweep_op': 'add', 'sweep_diameter': 8,
                'sweep_path': [[30, 20], [50, 20], [60, 30]]}
        st = sk.solid_stats(_box_part([feat]))
        self.assertTrue(st['available'])
        self.assertTrue(st['valid'])
        self.assertGreater(st['volume_mm3'], 100000.0)
    def test_revolve_add_valid_and_changes_volume(self) -> None:
        feat = {'id': 'rev1', 'name': '旋转凸台', 'type': 'revolve', 'x': 35, 'y': 25, 'depth': 0,
                'through': False, 'corner_radius': 0, 'hole_strategy': 'auto', 'enabled': True,
                'polygon_points': [[30, 15], [40, 15], [40, 35], [30, 35]],
                'revolve_op': 'add', 'revolve_axis': 'y', 'revolve_axis_pos': 25.0, 'revolve_angle': 360}
        st = sk.solid_stats(_box_part([feat]))
        self.assertTrue(st['available'])
        self.assertTrue(st['valid'])
        self.assertGreater(st['volume_mm3'], 100000.0)
    def test_shell_volume(self) -> None:
        feat = {'id': 'f_shell', 'name': 'shell', 'type': 'shell', 'x': 50, 'y': 25, 'length': 100,
                'width': 50, 'depth': 2, 'through': True, 'enabled': True}
        st = sk.solid_stats(_box_part([feat]))
        # 100×50×20 外 box，顶面开口，壁/底 2mm → 外部 100000 − 内部 96×46×18=79488
        self.assertAlmostEqual(st['volume_mm3'], 100 * 50 * 20 - 96 * 46 * 18, delta=10)
        self.assertTrue(st['valid'])
    def test_tessellation_matches_box(self) -> None:
        mesh = sk.tessellate_part(_box_part(), 0.15)
        self.assertTrue(mesh['available'])
        self.assertGreater(mesh['triangle_count'], 0)
        self.assertGreater(mesh['vertex_count'], 0)
        self.assertEqual(len(mesh['positions']), mesh['vertex_count'] * 3)
        self.assertEqual(len(mesh['indices']), mesh['triangle_count'] * 3)
        self.assertLess(max(mesh['indices']), mesh['vertex_count'])
        xs = mesh['positions'][0::3]
        ys = mesh['positions'][1::3]
        zs = mesh['positions'][2::3]
        self.assertAlmostEqual(min(xs), 0.0, places=2)
        self.assertAlmostEqual(max(xs), 100.0, places=2)
        self.assertAlmostEqual(min(zs), -20.0, places=2)
        self.assertAlmostEqual(max(zs), 0.0, places=2)

    def test_solid_mesh_endpoint(self) -> None:
        client = TestClient(app)
        p = _box_part([{'id': 'h1', 'name': 'h', 'type': 'hole', 'x': 50, 'y': 25, 'diameter': 12, 'depth': 20, 'through': True, 'enabled': True}])
        r = client.post('/api/solid/mesh', json={'part': p.model_dump(), 'deflection': 0.2})
        self.assertEqual(r.status_code, 200)
        d = r.json()
        self.assertTrue(d['available'])
        self.assertTrue(d['stats']['valid'])
        self.assertGreater(d['mesh']['triangle_count'], 0)


if __name__ == '__main__':
    unittest.main()
