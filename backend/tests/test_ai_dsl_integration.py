"""build_part_from_prompt 走 dsl_ops 增量路径的集成测试（零重试、不丢旧特征、跳过整份 part 校验）。"""
from __future__ import annotations

import asyncio
import json
import unittest
from unittest.mock import patch

from app.models.schemas import AIProviderConfig, FeatureItem, PartModel
from app.services import ai_service


class TestAIDslIntegration(unittest.TestCase):
    def test_live_dsl_ops_single_call_preserves_existing_features(self) -> None:
        base = PartModel(
            id="p_base",
            name="既有零件",
            source="preset",
            length_x=100,
            width_y=80,
            thickness_z=12,
            stock_x=104,
            stock_y=84,
            stock_z=13,
            stock_top_allowance=1,
            origin_mode="top_center",
            material_id="a3_steel",
            has_body=True,
            has_stock=True,
            features=[
                FeatureItem(
                    id="f_keep",
                    name="既有孔",
                    type="hole",
                    x=20,
                    y=20,
                    diameter=8,
                    depth=12,
                    through=True,
                )
            ],
        )
        cfg = AIProviderConfig(provider="openai", base_url="https://api.example.com", api_key="sk-test", model="gpt-test")
        calls = 0

        class _Resp:
            status_code = 200

            def json(self):
                return {
                    "model": "gpt-test",
                    "choices": [
                        {
                            "finish_reason": "stop",
                            "message": {
                                "content": json.dumps(
                                    {
                                        "summary": "已追加 Ø6 型腔与安装孔",
                                        "dsl_ops": [
                                            {"op": "add_pocket", "x": 60, "y": 40, "length": 20, "width": 16, "depth": 5},
                                            {"op": "add_hole_pattern", "pattern": "single", "x": 80, "y": 60, "diameter": 6, "through": True},
                                        ],
                                    },
                                    ensure_ascii=False,
                                )
                            },
                        }
                    ],
                }

        async def fake_post(base_url, api_key, payload, timeout_s=60.0, max_retries=2):
            nonlocal calls
            calls += 1
            return _Resp()

        with patch.object(ai_service, "_post_chat_completions_with_retry", fake_post):
            res = asyncio.run(ai_service.build_part_from_prompt("右侧加一个型腔和一个 Ø6 通孔", base, cfg))

        self.assertEqual(calls, 1)  # 零 retries、零 schema 自修
        self.assertTrue(res.used_live_ai)
        self.assertIn("DSL", res.provider_label)
        ids = [f.id for f in res.part.features]
        self.assertIn("f_keep", ids)  # 既有特征完好保留
        self.assertEqual(len(res.part.features), 3)


if __name__ == "__main__":
    unittest.main()
