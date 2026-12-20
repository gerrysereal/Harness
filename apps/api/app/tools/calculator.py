import ast
import math
import operator
from collections.abc import Callable
from typing import Any

CALCULATOR_TOOL_SCHEMA: dict[str, Any] = {
    "type": "function",
    "function": {
        "name": "calculator",
        "description": "Evaluate a mathematical expression safely.",
        "parameters": {
            "type": "object",
            "properties": {"expression": {"type": "string"}},
            "required": ["expression"],
        },
    },
}

_BIN_OPS: dict[type[ast.operator], Callable[[float, float], float]] = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.FloorDiv: operator.floordiv,
    ast.Mod: operator.mod,
    ast.Pow: operator.pow,
}
_UNARY_OPS: dict[type[ast.unaryop], Callable[[float], float]] = {
    ast.UAdd: operator.pos,
    ast.USub: operator.neg,
}
def _safe_round(value: float, ndigits: float = 0.0) -> float:
    return float(round(value, int(ndigits)))


_FUNCS: dict[str, Callable[..., float]] = {
    "abs": abs,
    "round": _safe_round,
    "sqrt": math.sqrt,
    "sin": math.sin,
    "cos": math.cos,
    "tan": math.tan,
    "log": math.log,
    "log10": math.log10,
    "exp": math.exp,
    "floor": math.floor,
    "ceil": math.ceil,
}
_CONSTS: dict[str, float] = {"pi": math.pi, "e": math.e}


def _eval_node(node: ast.AST, depth: int = 0) -> float:
    if depth > 20:
        raise ValueError("Expression too deeply nested")
    if isinstance(node, ast.Constant) and isinstance(node.value, int | float) and not isinstance(
        node.value, bool
    ):
        return float(node.value)
    if isinstance(node, ast.Name) and node.id in _CONSTS:
        return _CONSTS[node.id]
    if isinstance(node, ast.UnaryOp) and type(node.op) in _UNARY_OPS:
        return _UNARY_OPS[type(node.op)](_eval_node(node.operand, depth + 1))
    if isinstance(node, ast.BinOp) and type(node.op) in _BIN_OPS:
        left = _eval_node(node.left, depth + 1)
        right = _eval_node(node.right, depth + 1)
        if isinstance(node.op, ast.Pow) and abs(right) > 1000:
            raise ValueError("Exponent out of safe range")
        return _BIN_OPS[type(node.op)](left, right)
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in _FUNCS:
        if node.keywords or len(node.args) > 2:
            raise ValueError("Unsupported function arguments")
        args = [_eval_node(arg, depth + 1) for arg in node.args]
        return float(_FUNCS[node.func.id](*args))
    raise ValueError("Disallowed expression element")


def safe_calculate(expression: str) -> str:
    cleaned = expression.strip()
    if not cleaned or len(cleaned) > 200:
        raise ValueError("Expression must be 1..200 characters")
    tree = ast.parse(cleaned, mode="eval")
    result = _eval_node(tree.body)
    if math.isnan(result) or math.isinf(result):
        raise ValueError("Result is not finite")
    return str(int(result)) if result.is_integer() else f"{result:.12g}"
