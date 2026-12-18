import unittest

from fastapi.testclient import TestClient

from app.main import app
from app.models.schemas import PartModel
from app.services.cam_engine import _surface_heightfield


def _revolve_part() -> dict:
    return {
        'id': 'p', 'name': 't', 'source': 'image_ai', 'part_shape': 'rectangular',
        'length_x': 100, 'width_y': 50, 'thickness_z': 20, 'has_body': True, 'has_stock': True,
        'stock_shape': 'rectangular', 'stock_x': 104, 'stock_y': 54, 'stock_z': 21.5,
        'stock_top_allowance': 1, 'origin_mode': 'top_front_left', 'material_id': 'a3_steel',
        'dimensions_verified': True,
        'features': [
            {'id': 'rev1', 'name': '旋转凸台', 'type': 'revolve', 'x': 35, 'y': 25, 'depth': 0,
             'through': False, 'corner_radius': 0, 'hole_strategy': 'auto', 'enabled': True,
             'polygon_points': [[30, 15], [40, 15], [40, 35], [30, 35]],
             'revolve_op': 'add', 'revolve_axis': 'y', 'revolve_axis_pos': 25.0, 'revolve_angle': 360},
            {'id': 'f_surface_finish_1', 'name': '3D 自由曲面平行精加工', 'type': 'surface_finish',
             'x': 50, 'y': 25, 'length': 100, 'width': 50, 'depth': 20, 'through': False,
             'corner_radius': 0, 'hole_strategy': 'auto', 'wall_finish_allowance': 0,
             'floor_finish_allowance': 0, 'chamfer': 0, 'enabled': True, 'notes': ''},
        ],
    }


class TestSurfaceMeshFallback(unittest.TestCase):
    def test_heightfield_from_kernel_mesh(self) -> None:
        part = PartModel(**_revolve_part())
        self.assertIsNone(part.custom_mesh_positions)
        hf = _surface_heightfield(part, 0.5)
        self.assertIsNotNone(hf)
        xs, ys, h = hf
        self.assertGreater(float(h.max()), 1.0)

    def test_plan_surface_finish_without_custom_mesh(self) -> None:
        client = TestClient(app)
        tools = client.get('/api/presets').json()['default_tools']
        r = client.post('/api/plan', json={'part': _revolve_part(), 'machine_id': 'mitsubishi_m70_manual', 'tools': tools})
        self.assertEqual(r.status_code, 200)
        d = r.json()
        ops = [o for o in d['operations'] if o['op_type'] == 'surface_finish']
        self.assertTrue(ops)
        segs = [s for s in d['toolpath_segments'] if s['op_id'] == ops[0]['id']]
        self.assertGreater(len(segs), 100)


if __name__ == '__main__':
    unittest.main()
