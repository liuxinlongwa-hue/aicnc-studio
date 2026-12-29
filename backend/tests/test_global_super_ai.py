"""全局 AI 助手增强能力单元测试：行程预检、夹具增删清、原点/余量/撤销/导出、重试阶梯与上下文透传。"""
from __future__ import annotations

import asyncio
import json
import unittest
from unittest.mock import AsyncMock, patch

from app.data.presets import DEFAULT_BLANK_PART, DEFAULT_TOOLS, MACHINES
from app.models.schemas import (
    AIChatTurn,
    AIProviderConfig,
    AgentSettings,
    GlobalCommandRequest,
    GlobalOption,
)
from app.services.global_actions import (
    GLOBAL_ACTIONS,
    GlobalActionContext,
    build_global_system_prompt,
    dispatch_global_actions,
    list_global_capabilities,
    register_global_action,
)
from app.services.global_assistant import (
    _check_part_vs_machine_travel,
    apply_fixture_ops,
    run_global_assistant,
)


class _FakeResponse:
    def __init__(self, status_code: int, body: dict):
        self.status_code = status_code
        self._body = body

    def json(self) -> dict:
        return self._body


class TestGlobalSuperAI(unittest.TestCase):
    def test_check_part_vs_machine_travel(self) -> None:
        part = DEFAULT_BLANK_PART.model_copy(deep=True)
        part.length_x = 120.0
        part.width_y = 80.0
        part.thickness_z = 20.0
        part.stock_x = 120.0
        part.stock_y = 80.0
        part.stock_z = 20.0
        self.assertEqual(_check_part_vs_machine_travel(part, 300, 200, 100), [])

        part.length_x = 350.0
        part.width_y = 250.0
        part.thickness_z = 120.0
        warns = _check_part_vs_machine_travel(part, 300, 200, 100)
        self.assertEqual(len(warns), 3)
        self.assertTrue(any("X 向" in w for w in warns))
        self.assertTrue(any("Y 向" in w for w in warns))
        self.assertTrue(any("Z 向" in w for w in warns))

    def test_apply_fixture_ops(self) -> None:
        part = DEFAULT_BLANK_PART.model_copy(deep=True)
        part.fixtures = []
        p1, n1 = apply_fixture_ops(
            part,
            [
                {"op": "add_fixture", "name": "左压板", "kind": "clamp", "x_min": 0, "x_max": 12, "y_min": 0, "y_max": 20, "z_min": 0, "z_max": 10},
                {"op": "add_fixture", "name": "前虎钳", "kind": "vise_jaw", "x_min": 0, "x_max": 100, "y_min": -10, "y_max": 0, "z_min": 0, "z_max": 15},
            ],
        )
        self.assertEqual(len(p1.fixtures), 2)
        self.assertEqual(len(n1), 2)

        p2, n2 = apply_fixture_ops(p1, [{"op": "delete_fixture", "name": "左压板"}])
        self.assertEqual(len(p2.fixtures), 1)
        self.assertEqual(p2.fixtures[0].name, "前虎钳")
        self.assertTrue(any("已删除" in n for n in n2))

        p3, n3 = apply_fixture_ops(p2, [{"op": "clear_fixtures"}])
        self.assertEqual(p3.fixtures, [])
        self.assertTrue(any("清空" in n for n in n3))

    def test_run_global_assistant_fields_and_retry_ladder(self) -> None:
        part = DEFAULT_BLANK_PART.model_copy(deep=True)
        part.length_x = 180.0
        part.width_y = 120.0
        part.thickness_z = 25.0
        part.stock_x = 180.0
        part.stock_y = 120.0
        part.stock_z = 25.0

        # 取一个小行程机床，确保放大后触发行程预警
        machine = next(iter(MACHINES.values())).model_copy(
            update={"travel_x": 300.0, "travel_y": 200.0, "travel_z": 100.0}
        )
        req = GlobalCommandRequest(
            goal="放大两倍，原点改中心，顶面余量改 2mm，加一个左压板，导出 step，并撤销1步",
            part=part,
            machine=machine,
            machines=[GlobalOption(id=machine.id, name=machine.short_name)],
            materials=[GlobalOption(id=part.material_id, name="6061 铝")],
            tools=[t.model_copy(deep=True) for t in DEFAULT_TOOLS],
            settings=AgentSettings(),
            ai_config=AIProviderConfig(
                provider="deepseek",
                base_url="https://api.deepseek.com/v1",
                api_key="sk-test",
                model="deepseek-flash",
            ),
            chat_history=[AIChatTurn(role="user", content="上次把材料换成了铝")],
            safety_checks=[{"title": "刀长检查", "status": "error", "detail": "刃长不足", "suggestion": "换长刃刀"}],
            operations_summary=[{"order": 1, "op_label": "飞面", "status": "ok", "skipped": False}],
        )

        # 第 1 次返回空内容触发重试阶梯，第 2 次返回合法 JSON
        llm_json = {
            "summary": "已放大 2 倍并更新原点、余量与夹具",
            "scale_factor": 2,
            "origin_mode": "top_center",
            "stock_top_allowance": 2.0,
            "fixture_ops": [{"op": "add_fixture", "name": "左压板", "kind": "clamp", "x_min": 0, "x_max": 15, "y_min": 0, "y_max": 25, "z_min": 0, "z_max": 12}],
            "undo_steps": 1,
            "export_action": "step",
        }
        mock_post = AsyncMock(
            side_effect=[
                _FakeResponse(200, {"choices": [{"message": {"content": ""}, "finish_reason": "length"}]}),
                _FakeResponse(200, {"choices": [{"message": {"content": json.dumps(llm_json, ensure_ascii=False)}, "finish_reason": "stop"}]}),
            ]
        )

        with patch("app.services.global_assistant._post_chat_completions_with_retry", mock_post):
            res = asyncio.run(run_global_assistant(req))

        self.assertTrue(res.used_live_ai)
        self.assertEqual(mock_post.call_count, 2)
        sent_payload = mock_post.call_args_list[0].args[2]
        self.assertEqual(sent_payload["max_tokens"], 4096)
        user_ctx = json.loads(sent_payload["messages"][-1]["content"])
        self.assertEqual(len(user_ctx["current_safety_checks"]), 1)
        self.assertEqual(len(user_ctx["current_operations"]), 1)
        self.assertTrue(any(m["content"] == "上次把材料换成了铝" for m in sent_payload["messages"]))

        self.assertIsNotNone(res.updated_part)
        assert res.updated_part is not None
        self.assertEqual(res.updated_part.origin_mode, "top_center")
        self.assertEqual(res.updated_part.stock_top_allowance, 2.0)
        self.assertEqual(len(res.updated_part.fixtures), 1)
        self.assertEqual(res.undo_steps, 1)
        self.assertEqual(res.export_action, "step")
        # 180*2=360 > 300, 120*2=240 > 200 -> 至少 2 条行程超限预警
        self.assertGreaterEqual(len(res.warnings), 2)

    def test_registry_auto_adapts_prompt_capabilities_and_dispatch(self) -> None:
        prompt = build_global_system_prompt()
        caps = {c["name"] for c in list_global_capabilities()}
        self.assertTrue(caps.issuperset({"machine_id", "material_id", "settings", "overrides", "dsl_ops", "tool_ops", "fixture_ops", "origin_mode", "stock_top_allowance", "undo_steps", "redo_steps", "export_action", "goto_step", "scale_factor"}))
        # 验证动态自省覆盖了以前硬编码遗漏的枚举/原语
        self.assertIn("datum_hole_center", prompt)
        self.assertIn("center_drill", prompt)
        self.assertIn("set_cam_override", prompt)

        # 动态注册一个新动作：无需改 global_assistant.py / main.py 即可自动进 prompt、能力接口与分发
        test_key = "_test_dynamic_note"
        try:
            @register_global_action(
                test_key,
                order=999,
                description="测试动态动作",
                json_spec='null 或 "任意备注"',
                rule='- 测试动态动作规则。',
            )
            def _handle_test(ctx: GlobalActionContext, raw: object) -> None:
                ctx.applied_notes.append(f"动态动作触发：{raw}")

            self.assertIn(test_key, build_global_system_prompt())
            self.assertIn(test_key, {c["name"] for c in list_global_capabilities()})

            part = DEFAULT_BLANK_PART.model_copy(deep=True)
            machine = next(iter(MACHINES.values()))
            req = GlobalCommandRequest(goal="test", part=part, machine=machine)
            ctx = GlobalActionContext(req=req, machine_ids=[machine.id], material_ids=[part.material_id], work_part=part)
            dispatch_global_actions(ctx, {test_key: "hello"})
            self.assertEqual(ctx.applied_notes, ["动态动作触发：hello"])
        finally:
            GLOBAL_ACTIONS.pop(test_key, None)


if __name__ == "__main__":
    unittest.main()
