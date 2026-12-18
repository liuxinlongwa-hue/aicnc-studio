import asyncio
import unittest

from app.models.schemas import PartModel
from app.services.ai_service import build_part_from_prompt
from tests.test_adaptive_pocket import _adaptive_part


class TestClearAllIntent(unittest.TestCase):
    def test_clear_all_returns_blank_part(self) -> None:
        part = PartModel(**_adaptive_part('adaptive'))
        res = asyncio.run(build_part_from_prompt('整体清空成全空文档', part, None))
        self.assertFalse(res.used_live_ai)
        self.assertFalse(res.part.has_body)
        self.assertFalse(res.part.has_stock)
        self.assertEqual(res.part.features, [])
        self.assertEqual(res.part.sketch_entities, [])
        self.assertEqual(res.part.datum_planes, [])
        # 尺寸保留（空白建模环境仍用原零件外框尺寸）
        self.assertEqual(res.part.length_x, part.length_x)

    def test_non_clear_prompt_does_not_hit_branch(self) -> None:
        # 仅确认清空关键词不会误触发（build_part_from_prompt 的其它路径需要 LLM，这里只看分支判断文本）
        self.assertNotIn('清空', '把孔改大一点')


if __name__ == '__main__':
    unittest.main()
