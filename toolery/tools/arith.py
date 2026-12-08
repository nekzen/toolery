"""Plain arithmetic for mock calculators: no names but a few math functions
and constants, no attributes, no calls but those functions."""
from __future__ import annotations

import ast
import math
import operator

_BIN = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul,
        ast.Div: operator.truediv, ast.FloorDiv: operator.floordiv,
        ast.Mod: operator.mod, ast.Pow: operator.pow}
_UNARY = {ast.UAdd: operator.pos, ast.USub: operator.neg}
_FUNCS = {"sqrt": math.sqrt, "log": math.log, "ln": math.log, "log10": math.log10,
          "exp": math.exp, "sin": math.sin, "cos": math.cos, "tan": math.tan,
          "abs": abs, "round": round}
_CONSTS = {"pi": math.pi, "e": math.e}


def _ev(n: ast.AST) -> float:
    if isinstance(n, ast.Expression):
        return _ev(n.body)
    if isinstance(n, ast.Constant) and isinstance(n.value, int | float) and not isinstance(n.value, bool):
        return n.value
    if isinstance(n, ast.BinOp) and type(n.op) in _BIN:
        left, right = _ev(n.left), _ev(n.right)
        if isinstance(n.op, ast.Pow) and abs(right) > 1000:
            raise ValueError("exponent too large")
        return _BIN[type(n.op)](left, right)
    if isinstance(n, ast.UnaryOp) and type(n.op) in _UNARY:
        return _UNARY[type(n.op)](_ev(n.operand))
    if isinstance(n, ast.Name) and n.id in _CONSTS:
        return _CONSTS[n.id]
    if isinstance(n, ast.Call) and not n.keywords:
        f = n.func
        name = f.attr if isinstance(f, ast.Attribute) and isinstance(f.value, ast.Name) and f.value.id == "math" \
            else f.id if isinstance(f, ast.Name) else None
        if name in _FUNCS:
            return _FUNCS[name](*[_ev(a) for a in n.args])
    raise ValueError("not plain arithmetic")


def safe_eval(expr: str) -> float | int | None:
    """The value of `expr`, rounded to 4 decimals when not whole, or None
    when it is not plain arithmetic (or fails: division by zero...)."""
    expr = expr.replace("^", "**").replace("×", "*").replace("÷", "/").replace("√", "sqrt").strip()
    if not expr or len(expr) > 200:
        return None
    try:
        v = _ev(ast.parse(expr, mode="eval"))
    except (ValueError, SyntaxError, ZeroDivisionError, OverflowError, TypeError, RecursionError):
        return None
    if isinstance(v, complex):
        return None
    if isinstance(v, float) and v.is_integer() and abs(v) < 1e15:
        return int(v)
    return round(v, 4) if isinstance(v, float) else v
