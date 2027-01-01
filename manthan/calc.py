"""A safe calculator for the model: arithmetic only, no Python `eval`."""

from __future__ import annotations

import ast
import math
import operator
import re
import statistics


class CalcError(ValueError):
    pass


def _pct(a, b):
    return a / b * 100


def _growth(new, old):
    return (new - old) / old * 100


FUNCS = {
    "abs": abs, "round": round, "min": min, "max": max, "sum": sum, "sqrt": math.sqrt, "log": math.log,
    "log10": math.log10, "exp": math.exp, "ceil": math.ceil, "floor": math.floor, "pow": pow,
    "mean": lambda *a: statistics.fmean(_flat(a)), "avg": lambda *a: statistics.fmean(_flat(a)),
    "median": lambda *a: statistics.median(_flat(a)), "pct": _pct, "percent": _pct, "growth": _growth,
}
CONSTS = {"pi": math.pi, "e": math.e}
BINOPS = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.Div: operator.truediv,
          ast.FloorDiv: operator.floordiv, ast.Mod: operator.mod, ast.Pow: operator.pow}
UNARY = {ast.UAdd: operator.pos, ast.USub: operator.neg}


def _flat(args):
    out = []
    for a in args:
        if isinstance(a, (list, tuple)):
            out.extend(a)
        else:
            out.append(a)
    if not out:
        raise CalcError("needs at least one number")
    return out


def _eval(node):
    if isinstance(node, ast.Expression):
        return _eval(node.body)
    if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)) and not isinstance(node.value, bool):
        return node.value
    if isinstance(node, ast.BinOp) and type(node.op) in BINOPS:
        left, right = _eval(node.left), _eval(node.right)
        if isinstance(node.op, ast.Pow) and (abs(right) > 1000 or abs(left) > 1e12):
            raise CalcError("power too large")
        return BINOPS[type(node.op)](left, right)
    if isinstance(node, ast.UnaryOp) and type(node.op) in UNARY:
        return UNARY[type(node.op)](_eval(node.operand))
    if isinstance(node, (ast.List, ast.Tuple)):
        return [_eval(e) for e in node.elts]
    if isinstance(node, ast.Name) and node.id in CONSTS:
        return CONSTS[node.id]
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in FUNCS and not node.keywords:
        args = [_eval(a) for a in node.args]
        if node.func.id in ("sum", "min", "max") and len(args) == 1 and isinstance(args[0], list):
            return FUNCS[node.func.id](args[0])
        if node.func.id in ("sum",):
            return sum(_flat(args))
        return FUNCS[node.func.id](*args)
    raise CalcError(f"not allowed: {ast.dump(node)[:60]}")


def calculate(expression: str):
    expr = expression.strip().replace("×", "*").replace("÷", "/").replace("−", "-").replace("^", "**")
    if not re.search(r"[A-Za-z_]\s*\(", expr):  # no function call: commas are thousands separators
        expr = re.sub(r"(?<=\d),(?=\d)", "", expr)
    if len(expr) > 500:
        raise CalcError("expression too long")
    try:
        tree = ast.parse(expr, mode="eval")
    except SyntaxError as exc:
        raise CalcError(f"could not read the expression: {exc.msg}") from None
    try:
        value = _eval(tree)
    except ZeroDivisionError:
        raise CalcError("division by zero") from None
    except (OverflowError, ValueError, TypeError) as exc:
        raise CalcError(str(exc)) from None
    if isinstance(value, float):
        if value.is_integer() and abs(value) < 1e15:
            return int(value)
        return round(value, 10)
    return value
