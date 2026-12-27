# -*- coding: utf-8 -*-
"""ModePack 公式 DSL：受限 AST 求值器。

只允许算术、比较、布尔、三元表达式和少量纯函数；不执行任意 Python。
除零 / 零模返回 0（让规则包在极端数值下也不会崩），非有限数或超大中间值抛错。
"""
from __future__ import annotations

import ast
import math
import re
from dataclasses import dataclass
from functools import lru_cache
from typing import Mapping

from app.mode_packs.schema import FORMULA_CONSTANTS, FORMULA_FUNCTIONS


class FormulaError(ValueError):
    """公式语法/名字/类型/数值域错误。"""


_MAX_ABS = 1e15
_MAX_NODES = 240
_MAX_EXP = 32


def _check_number(value: float, where: str = "公式") -> float:
    number = float(value)
    if not math.isfinite(number) or abs(number) > _MAX_ABS:
        raise FormulaError(f"{where}结果超出可表示范围")
    return number


@dataclass(frozen=True)
class CompiledFormula:
    expression: str
    tree: ast.Expression
    names: frozenset[str]
    functions: frozenset[str]

    def evaluate(self, values: Mapping[str, float], where: str = "公式") -> float:
        try:
            result = _Eval(values, where).visit(self.tree.body)
        except FormulaError:
            raise
        except (OverflowError, ValueError, ZeroDivisionError) as exc:
            raise FormulaError(f"{where}无法计算：{exc}") from exc
        except RecursionError as exc:
            raise FormulaError(f"{where}嵌套过深") from exc
        result = float(result)
        if not math.isfinite(result) or abs(result) > _MAX_ABS:
            raise FormulaError(f"{where}结果超出可表示范围")
        return result


class _Eval:
    def __init__(self, values: Mapping[str, float], where: str):
        self.values = values
        self.where = where

    def visit(self, node: ast.AST) -> float:
        name = type(node).__name__
        method = getattr(self, f"visit_{name}", None)
        if method is None:
            raise FormulaError(f"{self.where}不支持语法 {name}")
        return method(node)

    def visit_Constant(self, node: ast.Constant) -> float:
        value = node.value
        if isinstance(value, bool):
            return 1.0 if value else 0.0
        if not isinstance(value, (int, float)):
            raise FormulaError(f"{self.where}只允许数字常量")
        return _check_number(float(value), self.where)

    def visit_Name(self, node: ast.Name) -> float:
        if node.id == "true":
            return 1.0
        if node.id == "false":
            return 0.0
        if node.id in self.values:
            return _check_number(float(self.values[node.id]), self.where)
        raise FormulaError(f"{self.where}引用了未知标识符 {node.id}")

    def visit_BinOp(self, node: ast.BinOp) -> float:
        left = self.visit(node.left)
        right = self.visit(node.right)
        op = type(node.op)
        if op is ast.Add:
            result = left + right
        elif op is ast.Sub:
            result = left - right
        elif op is ast.Mult:
            result = left * right
        elif op is ast.Div:
            result = left / right if right != 0 else 0.0
        elif op is ast.FloorDiv:
            result = left // right if right != 0 else 0.0
        elif op is ast.Mod:
            result = left % right if right != 0 else 0.0
        elif op is ast.Pow:
            if abs(right) > _MAX_EXP:
                raise FormulaError(f"{self.where}指数过大")
            if abs(left) > 1 and right > 0 and math.log10(abs(left)) * right > 15:
                raise FormulaError(f"{self.where}幂运算超出可表示范围")
            result = left ** right
        else:
            raise FormulaError(f"{self.where}不支持运算符 {op.__name__}")
        return _check_number(float(result), self.where)

    def visit_UnaryOp(self, node: ast.UnaryOp) -> float:
        value = self.visit(node.operand)
        if isinstance(node.op, ast.USub):
            return -value
        if isinstance(node.op, ast.UAdd):
            return value
        if isinstance(node.op, ast.Not):
            return 0.0 if value else 1.0
        raise FormulaError(f"{self.where}不支持一元运算")

    def visit_BoolOp(self, node: ast.BoolOp) -> float:
        if isinstance(node.op, ast.And):
            for item in node.values:
                if not self.visit(item):
                    return 0.0
            return 1.0
        if isinstance(node.op, ast.Or):
            for item in node.values:
                if self.visit(item):
                    return 1.0
            return 0.0
        raise FormulaError(f"{self.where}不支持布尔运算")

    def visit_Compare(self, node: ast.Compare) -> float:
        left = self.visit(node.left)
        for op, comparator in zip(node.ops, node.comparators):
            right = self.visit(comparator)
            if isinstance(op, ast.Eq):
                ok = left == right
            elif isinstance(op, ast.NotEq):
                ok = left != right
            elif isinstance(op, ast.Lt):
                ok = left < right
            elif isinstance(op, ast.LtE):
                ok = left <= right
            elif isinstance(op, ast.Gt):
                ok = left > right
            elif isinstance(op, ast.GtE):
                ok = left >= right
            else:
                raise FormulaError(f"{self.where}不支持比较运算符 {type(op).__name__}")
            if not ok:
                return 0.0
            left = right
        return 1.0

    def visit_IfExp(self, node: ast.IfExp) -> float:
        return self.visit(node.body) if self.visit(node.test) else self.visit(node.orelse)

    def visit_Call(self, node: ast.Call) -> float:
        if not isinstance(node.func, ast.Name):
            raise FormulaError(f"{self.where}只能调用内置纯函数")
        name = node.func.id
        if name not in FORMULA_FUNCTIONS:
            raise FormulaError(f"{self.where}未知函数 {name}")
        if node.keywords:
            raise FormulaError(f"{self.where}函数 {name} 不支持关键字参数")
        if any(isinstance(arg, ast.Starred) for arg in node.args):
            raise FormulaError(f"{self.where}不支持星号参数")
        # if 分支惰性求值，避免未选中的分支产生无谓计算。
        if name in {"if", "iif"}:
            if len(node.args) != 3:
                raise FormulaError(f"{self.where}if() 需要 3 个参数")
            return (
                self.visit(node.args[1])
                if self.visit(node.args[0])
                else self.visit(node.args[2])
            )
        args = [self.visit(arg) for arg in node.args]
        if name == "min":
            if not args:
                raise FormulaError(f"{self.where}min() 至少需要 1 个参数")
            return min(args)
        if name == "max":
            if not args:
                raise FormulaError(f"{self.where}max() 至少需要 1 个参数")
            return max(args)
        if name == "abs":
            if len(args) != 1:
                raise FormulaError(f"{self.where}abs() 需要 1 个参数")
            return abs(args[0])
        if name == "round":
            if len(args) not in (1, 2):
                raise FormulaError(f"{self.where}round() 需要 1 或 2 个参数")
            digits = int(args[1]) if len(args) == 2 else 0
            return float(round(args[0], max(-12, min(12, digits))))
        if name == "floor":
            if len(args) != 1:
                raise FormulaError(f"{self.where}floor() 需要 1 个参数")
            return float(math.floor(args[0]))
        if name == "ceil":
            if len(args) != 1:
                raise FormulaError(f"{self.where}ceil() 需要 1 个参数")
            return float(math.ceil(args[0]))
        if name == "clamp":
            if len(args) != 3:
                raise FormulaError(f"{self.where}clamp(x,lo,hi) 需要 3 个参数")
            low, high = (args[1], args[2]) if args[1] <= args[2] else (args[2], args[1])
            return min(max(args[0], low), high)
        raise FormulaError(f"{self.where}未知函数 {name}")  # pragma: no cover


_ALLOWED_NODES = (
    ast.Expression, ast.Constant, ast.Name, ast.Load, ast.BinOp, ast.UnaryOp,
    ast.BoolOp, ast.Compare, ast.IfExp, ast.Call, ast.keyword,
    ast.Add, ast.Sub, ast.Mult, ast.Div, ast.FloorDiv, ast.Mod, ast.Pow,
    ast.UAdd, ast.USub, ast.Not, ast.And, ast.Or,
    ast.Eq, ast.NotEq, ast.Lt, ast.LtE, ast.Gt, ast.GtE,
)


def _walk_validate(tree: ast.Expression) -> tuple[frozenset[str], frozenset[str]]:
    count = 0
    names: set[str] = set()
    functions: set[str] = set()
    for node in ast.walk(tree):
        count += 1
        if count > _MAX_NODES:
            raise FormulaError("公式过于复杂（节点数超限）")
        if not isinstance(node, _ALLOWED_NODES):
            raise FormulaError(f"不支持语法 {type(node).__name__}")
        if isinstance(node, ast.Name):
            if node.id in FORMULA_CONSTANTS:
                continue
            if node.id in FORMULA_FUNCTIONS:
                # 调用节点的 func 也会被 ast.walk 访问到；函数名不进入变量集合。
                continue
            names.add(node.id)
        elif isinstance(node, ast.Call):
            if not isinstance(node.func, ast.Name):
                raise FormulaError("只能调用内置纯函数（不能调用方法/属性）")
            func = node.func.id
            if func not in FORMULA_FUNCTIONS:
                raise FormulaError(f"未知函数 {func}")
            functions.add(func)
            if node.keywords:
                raise FormulaError(f"函数 {func} 不支持关键字参数")
            if len(node.args) > 16:
                raise FormulaError(f"函数 {func} 参数过多")
        elif isinstance(node, ast.Constant):
            value = node.value
            if not isinstance(value, (bool, int, float)):
                raise FormulaError("公式只允许数字/布尔常量")
            if isinstance(value, float) and not math.isfinite(value):
                raise FormulaError("公式不允许无限大或 NaN")
        elif isinstance(node, ast.BinOp) and isinstance(node.op, ast.Pow):
            pass
    return frozenset(names), frozenset(functions)


@lru_cache(maxsize=2048)
def compile_formula(expression: str) -> CompiledFormula:
    text = str(expression or "").strip()
    if not text:
        raise FormulaError("公式不能为空")
    if len(text) > 600:
        raise FormulaError("公式过长（上限 600 字符）")
    # Python 的 `if` 是关键字，不能当函数名；作者/模型写 `if(cond,a,b)` 时
    # 在词法层改写成内部函数名 `iif`，对外协议仍保持自然写法。
    parse_text = re.sub(r"\bif\s*\(", "iif(", text)
    try:
        tree = ast.parse(parse_text, mode="eval")
    except SyntaxError as exc:
        raise FormulaError(f"公式语法错误：{exc.msg}") from exc
    names, functions = _walk_validate(tree)
    return CompiledFormula(text, tree, names, functions)


def check_formula(expression: str, allowed: set[str] | frozenset[str], where: str) -> str | None:
    """返回错误字符串；None 表示通过。"""
    try:
        compiled = compile_formula(expression)
    except FormulaError as exc:
        return f"{where}: {exc}"
    unknown = sorted(compiled.names - set(allowed))
    if unknown:
        return f"{where}: 引用了未声明或尚未计算的变量 {', '.join(unknown)}"
    return None


def evaluate_formula(expression: str, values: Mapping[str, float], where: str = "公式") -> float:
    return compile_formula(expression).evaluate(values, where)


__all__ = ["FormulaError", "CompiledFormula", "compile_formula", "check_formula", "evaluate_formula"]
