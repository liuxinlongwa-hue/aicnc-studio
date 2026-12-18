"""清空后（has_body=false / has_stock=false）仍能正常 AI 建模与草图拉伸回归。"""
import asyncio
import json
import unittest
from unittest.mock import AsyncMock, patch

from app.models.schemas import AIProviderConfig, FeatureItem, PartModel
from app.services import ai_service


def _raw_resp(content: str, finish_reason: str = "stop"):
    class _R:
        status_code = 200

        def json(self):
            return {
                "model": "deepseek-flash",
                "choices": [{"message": {"content": content}, "finish_reason": finish_reason}],
            }

    return _R()


def _resp(reply: dict):
    return _raw_resp(json.dumps(reply, ensure_ascii=False), "stop")


CFG = AIProviderConfig(provider="deepseek", base_url="https://api.deepseek.com", api_key="k", model="deepseek-flash")

# 用户原话：清空后说「帮我建立一个繁琐的…圆角、弧度、槽、攻丝…阶梯」→ 离线兜底回了
# 「已按描述生成 45×58×5mm 零件（共 3 道特征）」，但 part.has_body 还是 false → 3D 空坐标系。
USER_PROMPT = "帮我建立一个繁琐的，然后高级一个的高级一些的模型，它包含圆角、包含弧度、包含槽以及孔以及攻丝之类的，然后还要有阶梯什么的这些"


def _cleared_part() -> PartModel:
    """handleClearAll / 后端确定性清空 后的空文档：has_body=false、has_stock=false，尺寸保留。"""
    return PartModel(
        id="p_cleared",
        name="清空后",
        length_x=45.0,
        width_y=58.0,
        thickness_z=5.0,
        has_body=False,
        has_stock=False,
        stock_x=45.0,
        stock_y=58.0,
        stock_z=5.0,
        stock_top_allowance=0.0,
        features=[],
        sketch_entities=[],
        datum_planes=[],
    )


def _disabled_placeholder() -> FeatureItem:
    """LLM 清空时「保留禁用占位特征」：enabled=false 的占位不算本体。"""
    return FeatureItem(id="ph_1", name="占位（已禁用）", type="hole", x=22.5, y=29.0, diameter=8.0, depth=5.0, through=True, enabled=False)


def _live_reply() -> dict:
    return {
        "summary": "已生成带圆角槽与阶梯的 45×58×5 零件",
        "part": {
            "name": "阶梯件",
            "length_x": 45,
            "width_y": 58,
            "thickness_z": 5,
            "has_body": False,
            "has_stock": False,
            "features": [
                {"id": "p1", "name": "阶梯型腔", "type": "pocket", "x": 22.5, "y": 29,
                 "length": 20, "width": 15, "depth": 2, "corner_radius": 2},
                {"id": "h1", "name": "通孔", "type": "hole", "x": 22.5, "y": 29,
                 "diameter": 8, "depth": 5, "through": True},
                {"id": "tf", "name": "顶面飞面", "type": "top_face", "x": 22.5, "y": 29,
                 "length": 45, "width": 58, "depth": 0.5},
            ],
        },
    }


class TestOfflineBuildAfterClear(unittest.TestCase):
    def test_offline_build_after_clear_sets_has_body_true(self) -> None:
        res = ai_service._offline_text_to_cad(USER_PROMPT, _cleared_part())
        self.assertTrue(res.part.has_body, "清空后离线建模新增了启用特征，has_body 必须补回 true")
        # 用户清空时选了无毛坯 → 仍保持精料无毛坯
        self.assertFalse(res.part.has_stock)
        self.assertGreaterEqual(len(res.part.features), 1)
        # 沿用清空后保留的尺寸
        self.assertEqual((res.part.length_x, res.part.width_y, res.part.thickness_z), (45.0, 58.0, 5.0))

    def test_offline_build_after_clear_with_disabled_placeholder(self) -> None:
        p = _cleared_part()
        p.features = [_disabled_placeholder()]
        res = ai_service._offline_text_to_cad(USER_PROMPT, p)
        self.assertTrue(res.part.has_body)
        # 占位仍保留（禁用），新加 2 个启用几何特征：与用户截图「共 3 道特征」一致
        self.assertEqual(len(res.part.features), 3)
        self.assertFalse(res.part.features[0].enabled)
        self.assertTrue(all(f.enabled for f in res.part.features[1:]))

    def test_disabled_placeholder_only_keeps_blank(self) -> None:
        p = _cleared_part()
        p.features = [_disabled_placeholder()]
        res = ai_service._offline_text_to_cad("看看这个", p)
        self.assertFalse(res.part.has_body, "只有禁用占位 / 没新增启用几何 → 仍是空白文档")

    def test_no_features_cleared_stays_blank(self) -> None:
        res = ai_service._offline_text_to_cad("看看这个", _cleared_part())
        self.assertFalse(res.part.has_body)


class TestLiveAiHasBodyAfterClear(unittest.TestCase):
    def test_live_part_has_body_false_but_features_is_repaired(self) -> None:
        mock = AsyncMock(return_value=_resp(_live_reply()))
        with patch.object(ai_service, "_post_chat_completions_with_retry", mock):
            res = asyncio.run(ai_service.build_part_from_prompt(USER_PROMPT, _cleared_part(), CFG))
        self.assertTrue(res.used_live_ai)
        self.assertGreaterEqual(len(res.part.features), 2)
        self.assertTrue(res.part.has_body, "live AI 返回 has_body=false + 启用特征 → 必须自动补回 true")
        self.assertFalse(res.part.has_stock)

    def test_live_clear_with_disabled_placeholder_stays_blank(self) -> None:
        reply = {
            "summary": "已清空全部，保留禁用占位特征",
            "part": {
                "name": "清空后",
                "length_x": 45, "width_y": 58, "thickness_z": 5,
                "has_body": False, "has_stock": False,
                "features": [
                    {"id": "ph1", "name": "占位（已禁用）", "type": "hole", "x": 22.5, "y": 29,
                     "diameter": 8, "depth": 5, "through": True, "enabled": False},
                ],
            },
        }
        mock = AsyncMock(return_value=_resp(reply))
        with patch.object(ai_service, "_post_chat_completions_with_retry", mock):
            res = asyncio.run(ai_service.build_part_from_prompt("把现有特征都删掉", _cleared_part(), CFG))
        self.assertFalse(res.part.has_body, "LLM 清空留下的 enabled=false 占位不能被推断成有本体")
        self.assertEqual(len(res.part.features), 1)
        self.assertFalse(res.part.features[0].enabled, "raw part 解析必须尊重 AI 的 enabled=false")


class TestSketchExtrudeBodyAfterClear(unittest.TestCase):
    def test_extrude_body_circle_after_clear_sets_has_body(self) -> None:
        ops = [
            {"op": "add_circle", "cx": 22.5, "cy": 29.0, "diameter": 20},
            {"op": "extrude_body", "source_ids": "last", "thickness": 8},
        ]
        updated, actions, did_extrude = ai_service._execute_sketch_ops(_cleared_part(), ops, [])
        self.assertTrue(updated.has_body, "清空后草图圆拉伸为零件本体 → has_body=true")
        self.assertTrue(did_extrude)
        self.assertEqual(updated.part_shape, "circular")
        self.assertEqual((updated.length_x, updated.width_y, updated.thickness_z), (20.0, 20.0, 8.0))
        self.assertEqual(updated.sketch_entities, [])
        self.assertTrue(any("拉伸为 3D 实体" in a for a in actions))

    def test_extrude_body_regular_polygon_after_clear_sets_has_body(self) -> None:
        ops = [
            {"op": "add_regular_polygon", "cx": 22.5, "cy": 29.0, "sides": 6, "radius": 12},
            {"op": "extrude_body", "source_ids": "last", "thickness": 8},
        ]
        updated, actions, did_extrude = ai_service._execute_sketch_ops(_cleared_part(), ops, [])
        self.assertTrue(updated.has_body, "清空后草图中正六边形拉伸为零件本体 → has_body=true")
        self.assertTrue(did_extrude)
        self.assertEqual(updated.part_shape, "freeform")
        self.assertGreaterEqual(len(updated.outline_points), 3)
        self.assertEqual(updated.thickness_z, 8.0)

    def test_extrude_body_rect_still_works_after_clear(self) -> None:
        ops = [
            {"op": "add_rect", "cx": 22.5, "cy": 29.0, "width": 30, "height": 20, "corner_radius": 3},
            {"op": "extrude_body", "source_ids": "last", "thickness": 8},
        ]
        updated, _actions, did_extrude = ai_service._execute_sketch_ops(_cleared_part(), ops, [])
        self.assertTrue(updated.has_body)
        self.assertTrue(did_extrude)
        self.assertEqual(updated.part_shape, "rectangular")


class TestDeepseekEmptyContentRetry(unittest.TestCase):
    def test_empty_content_retries_with_low_reasoning_and_gets_live_result(self) -> None:
        calls = []

        async def fake_post(base_url, api_key, payload, timeout_s=45.0, max_retries=2):
            calls.append(payload)
            if payload.get("reasoning_effort") == "low":
                return _resp(_live_reply())
            return _raw_resp("", "length")  # 模拟 reasoning 吃光 max_tokens

        with patch.object(ai_service, "_post_chat_completions_with_retry", fake_post):
            res = asyncio.run(ai_service.build_part_from_prompt(USER_PROMPT, _cleared_part(), CFG))
        self.assertEqual([c.get("reasoning_effort") for c in calls], ["high", "low"])
        self.assertGreaterEqual(calls[1].get("max_tokens", 0), 8192)
        self.assertTrue(res.used_live_ai, "空 content 降档重试成功 → 应返回 live 结果而不是离线兜底")
        self.assertTrue(res.part.has_body)

    def test_non_empty_content_does_not_retry(self) -> None:
        mock = AsyncMock(return_value=_resp(_live_reply()))
        with patch.object(ai_service, "_post_chat_completions_with_retry", mock):
            res = asyncio.run(ai_service.build_part_from_prompt(USER_PROMPT, _cleared_part(), CFG))
        self.assertEqual(mock.call_count, 1)
        self.assertTrue(res.used_live_ai)


if __name__ == "__main__":
    unittest.main()
