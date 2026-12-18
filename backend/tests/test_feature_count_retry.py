"""「特征太少了，至少 20 个特征」在线空 content 重试 + 离线多特征补齐回归。

真实复现（DeepSeek deepseek-flash）：
- reasoning_effort=high + max_tokens=4096：completion_tokens 4096 全是 reasoning_tokens，
  finish_reason=length、content 为空；low + 8192 仍可能再次吃光；low + 16384 才返回 JSON。
- 在线成功时也常只给 16~18 个特征，不到用户要的 20；离线兜底不解析「N 个特征」，原样复制 3 条。
"""
from __future__ import annotations

import asyncio
import json
import math
import unittest
from unittest.mock import patch

from app.models.schemas import AIProviderConfig, FeatureItem, PartModel
from app.services import ai_service

CFG = AIProviderConfig(provider="deepseek", base_url="https://api.deepseek.com", api_key="k", model="deepseek-flash")
PROMPT = "特征太少了，我需要特征多一点，至少需要十几个、20个特征吧"
PREV_PROMPT = "帮我建立一个繁琐的，然后高级一个的高级一些的模型，它包含圆角、包含弧度、包含槽以及孔以及攻丝之类的，然后还要有阶梯什么的这些"


def _cleared_part() -> PartModel:
    return PartModel(
        id="p_cleared", name="清空后", length_x=45.0, width_y=58.0, thickness_z=5.0,
        has_body=False, has_stock=False, stock_x=45.0, stock_y=58.0, stock_z=5.0,
        stock_top_allowance=0.0, features=[], sketch_entities=[], datum_planes=[],
    )


def _placeholder() -> FeatureItem:
    return FeatureItem(
        id="ph_1", name="占位（已禁用）", type="hole", x=15.0, y=29.0,
        diameter=8.0, depth=5.0, through=True, enabled=False,
    )


def _three_feature_state() -> PartModel:
    """还原用户上一轮：清空后离线兜底得到 45×58×5、共 3 道特征（含 1 个禁用占位）。"""
    p = _cleared_part()
    p.features = [_placeholder()]
    res = ai_service._offline_text_to_cad(PREV_PROMPT, p)
    assert len(res.part.features) == 3
    return res.part


def _live_reply_20() -> str:
    """一份 20 特征的合法在线回复（用离线补齐结果当素材，省得手写 20 条几何）。"""
    base = _three_feature_state()
    part = ai_service._offline_text_to_cad(PROMPT, base).part
    return json.dumps(
        {"summary": "已补足 20 个特征", "undo_steps": 0, "redo_steps": 0, "part": part.model_dump()},
        ensure_ascii=False,
    )


class _FakeStreamCtx:
    def __init__(self, lines: list[str]):
        self._lines = lines
        self.status_code = 200

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    async def aiter_lines(self):
        for line in self._lines:
            yield line

    async def aread(self):
        return b""


class _FakeAsyncClient:
    def __init__(self, lines: list[str]):
        self._lines = lines

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    def stream(self, *a, **k):
        return _FakeStreamCtx(self._lines)


class TestStreamMeta(unittest.TestCase):
    def test_stream_meta_records_finish_reason_usage_and_reasoning_chars(self) -> None:
        lines = [
            'data: {"model":"deepseek-flash","choices":[{"delta":{"reasoning_content":"想一想"}}]}',
            'data: {"choices":[{"delta":{"content":"{\\"a\\":"}}]}',
            'data: {"choices":[{"delta":{"content":"1}"},"finish_reason":"length"}]}',
            'data: {"choices":[],"usage":{"completion_tokens":4096,"completion_tokens_details":{"reasoning_tokens":4096}}}',
            "data: [DONE]",
        ]
        fake = _FakeAsyncClient(lines)
        got: list[str] = []
        with patch.object(ai_service.httpx, "AsyncClient", lambda *a, **k: fake):
            st, content, meta = asyncio.run(
                ai_service._post_chat_completions_stream(
                    "https://api.deepseek.com", "k", {"model": "deepseek-flash", "messages": []},
                    got.append,
                )
            )
        self.assertEqual(st, 200)
        self.assertEqual(content, '{"a":1}')
        self.assertEqual(meta.get("finish_reason"), "length")
        self.assertEqual(meta["usage"]["completion_tokens_details"]["reasoning_tokens"], 4096)
        self.assertEqual(meta.get("reasoning_chars"), 3)
        self.assertEqual(got, ['{"a":', "1}"])


class TestDeepseekRetryLadder(unittest.TestCase):
    def test_stream_empty_content_escalates_budget_to_16384(self) -> None:
        calls: list[tuple] = []
        good = _live_reply_20()

        async def fake_stream(base_url, api_key, payload, on_delta, timeout_s=120.0):
            calls.append((payload.get("reasoning_effort"), payload.get("max_tokens")))
            if payload.get("max_tokens", 0) < 16384:
                return 200, "", {"model": "deepseek-flash", "finish_reason": "length"}
            return 200, good, {"model": "deepseek-flash", "finish_reason": "stop"}

        with patch.object(ai_service, "_post_chat_completions_stream", fake_stream):
            res = asyncio.run(
                ai_service.build_part_from_prompt(PROMPT, _three_feature_state(), CFG, on_delta=lambda t: None)
            )
        self.assertEqual(calls, [("high", 4096), ("low", 8192), ("low", 16384)])
        self.assertTrue(res.used_live_ai)
        self.assertGreaterEqual(len(res.part.features), 20)

    def test_truncated_content_with_length_finish_also_retries(self) -> None:
        calls: list[int] = []
        good = _live_reply_20()

        async def fake_stream(base_url, api_key, payload, on_delta, timeout_s=120.0):
            calls.append(int(payload.get("max_tokens") or 0))
            if len(calls) == 1:
                return 200, '{"summary": "截断的', {"finish_reason": "length"}
            return 200, good, {"finish_reason": "stop"}

        with patch.object(ai_service, "_post_chat_completions_stream", fake_stream):
            res = asyncio.run(
                ai_service.build_part_from_prompt(PROMPT, _three_feature_state(), CFG, on_delta=lambda t: None)
            )
        self.assertEqual(calls, [4096, 8192])
        self.assertTrue(res.used_live_ai)

    def test_all_budgets_exhausted_falls_back_to_offline_and_still_gives_20(self) -> None:
        calls: list[tuple] = []

        async def fake_stream(base_url, api_key, payload, on_delta, timeout_s=120.0):
            calls.append((payload.get("reasoning_effort"), payload.get("max_tokens")))
            return 200, "", {"model": "deepseek-flash", "finish_reason": "length"}

        with patch.object(ai_service, "_post_chat_completions_stream", fake_stream):
            res = asyncio.run(
                ai_service.build_part_from_prompt(PROMPT, _three_feature_state(), CFG, on_delta=lambda t: None)
            )
        self.assertEqual(
            calls, [("high", 4096), ("low", 8192), ("low", 16384), ("low", 32768)]
        )
        self.assertFalse(res.used_live_ai)
        self.assertIn("在线模型调用异常", res.parsed_steps[0])
        self.assertGreaterEqual(len(res.part.features), 20)

    def test_needs_retry_predicate(self) -> None:
        self.assertTrue(ai_service._deepseek_needs_retry("", "length"))
        self.assertTrue(ai_service._deepseek_needs_retry("   ", "stop"))
        self.assertTrue(ai_service._deepseek_needs_retry('{"a":', "length"))
        self.assertFalse(ai_service._deepseek_needs_retry('{"a":1}', "stop"))


class TestRequestedFeatureCount(unittest.TestCase):
    def test_user_phrase_parses_to_20(self) -> None:
        self.assertEqual(ai_service._requested_feature_count(PROMPT), 20)

    def test_various_wording(self) -> None:
        self.assertEqual(ai_service._requested_feature_count("至少需要 15 个特征"), 15)
        self.assertEqual(ai_service._requested_feature_count("特征数量补到二十个"), 20)
        self.assertEqual(ai_service._requested_feature_count("特征太少了，再多来点特征"), 12)
        self.assertIsNone(ai_service._requested_feature_count("再加 5 个孔"))
        self.assertIsNone(ai_service._requested_feature_count("画一个 120×80×20 的板"))


class TestOfflineFeatureCountEnrichment(unittest.TestCase):
    def test_offline_followup_three_features_reaches_twenty(self) -> None:
        base = _three_feature_state()
        res = ai_service._offline_text_to_cad(PROMPT, base)
        self.assertFalse(res.used_live_ai)
        self.assertGreaterEqual(len(res.part.features), 20)
        self.assertIn("20 道特征", res.summary)
        enabled_types = {f.type for f in res.part.features if f.enabled}
        self.assertTrue({"hole", "slot", "pocket"} <= enabled_types, "是孔/槽/腔混合，不是清一色孔")
        # 既有 3 个特征一个都不丢（含禁用占位）
        old_ids = {f.id for f in base.features}
        self.assertTrue(old_ids <= {f.id for f in res.part.features})
        # 不改入参
        self.assertEqual(len(base.features), 3)

    def test_enriched_geometry_has_no_overlapping_enabled_holes(self) -> None:
        res = ai_service._offline_text_to_cad(PROMPT, _three_feature_state())
        holes = [f for f in res.part.features if f.type == "hole" and f.enabled]
        self.assertGreaterEqual(len(holes), 5)
        for i, a in enumerate(holes):
            for b in holes[i + 1:]:
                dist = math.hypot(a.x - b.x, a.y - b.y)
                self.assertGreaterEqual(dist, (a.diameter + b.diameter) / 2.0 - 1e-6, f"{a.id} 与 {b.id} 重叠")
        ids = [f.id for f in res.part.features]
        self.assertEqual(len(ids), len(set(ids)), "补齐特征的 id 必须唯一")
        self.assertEqual(ai_service.self_check_part_against_prompt(res.part, PROMPT), [])

    def test_normal_prompt_does_not_trigger_enrichment(self) -> None:
        base = _three_feature_state()
        res = ai_service._offline_text_to_cad("在中间打一个 12mm 的通孔", base)
        self.assertLess(len(res.part.features), 20)

    def test_self_check_flags_feature_count_shortfall(self) -> None:
        base = _three_feature_state()
        issues = ai_service.self_check_part_against_prompt(base, PROMPT)
        self.assertTrue(any("20 个特征" in s for s in issues), issues)


class TestOnlineCountTopUp(unittest.TestCase):
    def test_online_16_feature_reply_is_topped_up_to_20(self) -> None:
        base = _three_feature_state()
        full = ai_service._offline_text_to_cad(PROMPT, base).part
        reply_part = full.model_dump()
        reply_part["features"] = reply_part["features"][:16]

        class _Resp:
            status_code = 200

            def json(self):
                return {
                    "model": "deepseek-flash",
                    "choices": [{"message": {"content": json.dumps(
                        {"summary": "已补 16 个特征", "part": reply_part}, ensure_ascii=False
                    )}, "finish_reason": "stop"}],
                }

        async def fake(*a, **k):
            return _Resp()

        with patch.object(ai_service, "_post_chat_completions_with_retry", fake):
            res = asyncio.run(ai_service.build_part_from_prompt(PROMPT, base, CFG))
        self.assertTrue(res.used_live_ai)
        self.assertGreaterEqual(len(res.part.features), 20)
        self.assertTrue(any("补充" in s for s in res.parsed_steps), res.parsed_steps)


class TestSanitizeHoleOverlapLocal(unittest.TestCase):
    def _part_with_holes(self) -> PartModel:
        return PartModel(
            id="x", name="t", length_x=100.0, width_y=80.0, thickness_z=20.0,
            stock_x=100.0, stock_y=80.0, stock_z=20.0, stock_top_allowance=0.0,
            features=[
                FeatureItem(id="a", name="孔a", type="hole", x=20, y=20, diameter=6, depth=20, through=True),
                FeatureItem(id="b", name="孔b", type="hole", x=24, y=20, diameter=6, depth=20, through=True),
                FeatureItem(id="c", name="孔c", type="hole", x=60, y=60, diameter=6, depth=20, through=True),
                FeatureItem(id="d", name="孔d", type="hole", x=70, y=60, diameter=6, depth=20, through=True),
            ],
        )

    def test_overlap_moves_only_conflicting_hole(self) -> None:
        out, notes = ai_service._sanitize_ai_part(self._part_with_holes())
        pos = {f.id: (f.x, f.y) for f in out.features}
        self.assertEqual(pos["c"], (60.0, 60.0), "没冲突的孔不应被全盘重排")
        self.assertEqual(pos["d"], (70.0, 60.0))
        holes = out.features
        for i, a in enumerate(holes):
            for b in holes[i + 1:]:
                self.assertGreaterEqual(
                    math.hypot(a.x - b.x, a.y - b.y), (a.diameter + b.diameter) / 2.0 + 3.0,
                    "局部避让后所有孔都不该再重叠",
                )
        self.assertTrue(any("冲突孔" in n for n in notes), notes)

    def test_disabled_placeholder_does_not_force_relayout(self) -> None:
        p = _cleared_part()
        p.features = [
            _placeholder(),
            FeatureItem(id="h1", name="通孔", type="hole", x=15.0, y=29.0, diameter=4.0, depth=5.0, through=True),
        ]
        out, notes = ai_service._sanitize_ai_part(p)
        h1 = next(f for f in out.features if f.id == "h1")
        self.assertEqual((h1.x, h1.y), (15.0, 29.0))
        self.assertFalse(any("重叠" in n for n in notes), notes)


if __name__ == "__main__":
    unittest.main()
