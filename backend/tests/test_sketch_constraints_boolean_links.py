import math
import unittest

from app.models.schemas import (
    FeatureItem, PartModel, SketchConstraint, SketchEntity,
)
from app.services.sketch_solver import solve_sketch_constraints
from app.services.boolean_ops import boolean_combine
from app.services.feature_links import propagate_feature_links


def _part_with(ents, cons):
    return PartModel(sketch_entities=ents, sketch_constraints=cons)


class TestSketchSolver(unittest.TestCase):
    def test_horizontal_and_perpendicular(self) -> None:
        a = SketchEntity(id='a', kind='line', x1=0, y1=0, x2=10, y2=5)
        b = SketchEntity(id='b', kind='line', x1=0, y1=10, x2=5, y2=17)
        p = _part_with([a, b], [
            SketchConstraint(id='c1', kind='horizontal', a='a'),
            SketchConstraint(id='c2', kind='perpendicular', a='a', b='b'),
        ])
        out, notes = solve_sketch_constraints(p)
        aa, bb = out.sketch_entities
        self.assertAlmostEqual(aa.y2, aa.y1)
        ang_a = math.atan2(aa.y2 - aa.y1, aa.x2 - aa.x1)
        ang_b = math.atan2(bb.y2 - bb.y1, bb.x2 - bb.x1)
        d = abs(ang_b - ang_a) % (math.pi / 2)
        self.assertLess(min(d, math.pi / 2 - d), 1e-3)
        self.assertTrue(notes)

    def test_equal_length_concentric_tangent(self) -> None:
        a = SketchEntity(id='a', kind='line', x1=0, y1=0, x2=10, y2=0)
        b = SketchEntity(id='b', kind='line', x1=0, y1=5, x2=4, y2=5)
        c1 = SketchEntity(id='c1', kind='circle', cx=0, cy=0, radius=6, diameter=12)
        c2 = SketchEntity(id='c2', kind='circle', cx=20, cy=20, radius=3, diameter=6)
        p = _part_with([a, b, c1, c2], [
            SketchConstraint(id='e', kind='equal_length', a='a', b='b'),
            SketchConstraint(id='con', kind='concentric', a='c1', b='c2'),
            SketchConstraint(id='tg', kind='tangent', a='b', b='c1'),
        ])
        out, _ = solve_sketch_constraints(p)
        _, bb, cc1, cc2 = out.sketch_entities
        self.assertAlmostEqual(math.hypot(bb.x2 - bb.x1, bb.y2 - bb.y1), 10, places=3)
        self.assertAlmostEqual(cc2.cx, cc1.cx)
        line_d = abs((cc1.cx - bb.x1) * (bb.y2 - bb.y1) - (cc1.cy - bb.y1) * (bb.x2 - bb.x1)) / 10
        self.assertAlmostEqual(line_d, cc1.radius, places=2)


class TestBooleanOps(unittest.TestCase):
    def _p(self):
        return PartModel(features=[
            FeatureItem(id='p1', name='p1', type='pocket', x=50, y=40, length=40, width=30, depth=10),
            FeatureItem(id='p2', name='p2', type='pocket', x=60, y=50, length=40, width=30, depth=10),
        ])

    def test_union(self) -> None:
        out, notes = boolean_combine(self._p(), 'p1', 'p2', 'union')
        self.assertEqual(len(out.features), 1)
        self.assertGreaterEqual(len(out.features[0].polygon_points), 3)

    def test_difference(self) -> None:
        out, notes = boolean_combine(self._p(), 'p1', 'p2', 'difference')
        self.assertEqual(len(out.features), 1)
        self.assertTrue(out.features[0].polygon_points)


class TestFeatureLinks(unittest.TestCase):
    def test_link_position_and_diameter(self) -> None:
        prev = PartModel(features=[
            FeatureItem(id='h1', name='h1', type='hole', x=10, y=10, diameter=5, depth=5),
            FeatureItem(id='h2', name='h2', type='hole', x=15, y=10, diameter=5, depth=5, parent_id='h1', link_position=True, link_diameter=True),
        ])
        cur = prev.model_copy(deep=True)
        cur.features[0].x = 20
        cur.features[0].diameter = 8
        out, notes = propagate_feature_links(cur, prev)
        self.assertAlmostEqual(out.features[1].x, 25)
        self.assertAlmostEqual(out.features[1].diameter, 8)
        self.assertTrue(notes)


if __name__ == '__main__':
    unittest.main()
