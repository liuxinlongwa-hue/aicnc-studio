"""安全参数化表达式引擎（AST 白名单求值，绝不使用 eval()）。

支持全局命名参数（如 L=120, W=80, T=20, MARGIN=12）及基础算术（+ - * / ()），
并在参数变更时自动重算关联参数与边界约束。
"""
from __future__ import annotations

import ast
import operator
from typing import Mapping

from app.models.schemas import PartModel

_SAFE_OPS = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.USub: operator.neg,
    ast.UAdd: operator.pos,
}


def safe_eval_expr(expr: str, env: Mapping[str, float]) -> float:
    """用 Python AST 白名单安全求值简单数学表达式（禁止函数调用/属性访问/导入）。"""
    tree = ast.parse(expr.strip(), mode="eval")

    def _eval(node: ast.AST) -> float:
        if isinstance(node, ast.Expression):
            return _eval(node.body)
        if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
            return float(node.value)
        if isinstance(node, ast.Name):
            if node.id not in env:
                raise ValueError(f"未定义参数: {node.id}")
            return float(env[node.id])
        if isinstance(node, ast.BinOp) and type(node.op) in _SAFE_OPS:
            left = _eval(node.left)
            right = _eval(node.right)
            if isinstance(node.op, ast.Div) and abs(right) < 1e-12:
                raise ValueError("表达式除数为零")
            return float(_SAFE_OPS[type(node.op)](left, right))
        if isinstance(node, ast.UnaryOp) and type(node.op) in _SAFE_OPS:
            return float(_SAFE_OPS[type(node.op)](_eval(node.operand)))
        raise ValueError(f"不支持的表达式节点: {type(node).__name__}")

    return round(_eval(tree), 4)


def recompute_part_parameters(part: PartModel) -> tuple[PartModel, list[str]]:
    """按 part.parameters 中的表达式安全重算参数值并同步零件内置尺寸别名 L/W/T。"""
    out = part.model_copy(deep=True)
    notes: list[str] = []
    env: dict[str, float] = {
        "L": float(out.length_x),
        "W": float(out.width_y),
        "T": float(out.thickness_z),
    }
    for p in out.parameters:
        env[p.name] = float(p.value)

    for p in out.parameters:
        if p.expression and p.expression.strip():
            try:
                val = safe_eval_expr(p.expression, env)
                if abs(val - p.value) > 1e-4:
                    notes.append(f"参数 {p.name}: {p.value:g} → {val:g}（{p.expression}）")
                p.value = val
                env[p.name] = val
            except Exception as exc:
                notes.append(f"参数 {p.name} 表达式求值失败（{p.expression}）: {exc}")

    # 若用户显式定义了 L/W/T 参数，同步回零件外廓尺寸与毛坯尺寸
    if any(p.name == "L" for p in out.parameters) and env["L"] >= 5.0:
        out.length_x = round(env["L"], 2)
        if out.has_stock:
            out.stock_x = max(out.length_x, out.stock_x)
    if any(p.name == "W" for p in out.parameters) and env["W"] >= 5.0:
        out.width_y = round(env["W"], 2)
        if out.has_stock:
            out.stock_y = max(out.width_y, out.stock_y)
    if any(p.name == "T" for p in out.parameters) and env["T"] >= 0.5:
        out.thickness_z = round(env["T"], 2)
        if out.has_stock:
            out.stock_z = max(out.thickness_z, out.stock_z)

    return out, notes
