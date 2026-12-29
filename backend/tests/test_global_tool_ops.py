"""全局 AI 助手刀具增删改原语（apply_tool_ops）单测。"""
from __future__ import annotations

import unittest

from app.data.presets import DEFAULT_TOOLS
from app.services.global_assistant import apply_tool_ops


class TestGlobalAssistantToolOps(unittest.TestCase):
    def test_add_update_toggle_and_delete_tools(self) -> None:
        base = [t.model_copy(deep=True) for t in DEFAULT_TOOLS[:3]]
        updated, notes = apply_tool_ops(
            base,
            [
                {"op": "add_tool", "name": "Ø3 4刃铝用立铣刀", "type": "立铣刀", "diameter": 3.0, "flutes": 4, "suitable_for_steel": False},
                {"op": "toggle_tool", "t_number": base[0].t_number, "enabled": False},
                {"op": "update_tool", "t_number": base[1].t_number, "flutes": 6, "stickout": 40},
                {"op": "delete_tool", "t_number": base[2].t_number},
            ],
        )
        self.assertEqual(len(updated), 3)  # 3 + 1 - 1
        self.assertFalse(updated[0].enabled)
        self.assertEqual(updated[1].flutes, 6)
        self.assertEqual(updated[1].stickout, 40.0)
        new_tool = updated[-1]
        self.assertEqual(new_tool.type, "end_mill")
        self.assertEqual(new_tool.diameter, 3.0)
        self.assertFalse(new_tool.suitable_for_steel)
        self.assertGreaterEqual(len(notes), 4)


if __name__ == "__main__":
    unittest.main()
