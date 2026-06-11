"""变量解析引擎 — 占位符解析、作用域链、内置函数"""

import re
import random as _random
import string as _string
import time
import logging
from datetime import datetime
from typing import Any

from exceptions import ConfigError

logger = logging.getLogger(__name__)

# ─── 正则模式 ──────────────────────────────────────────────────────────────────

# {{step_id.var_name}} or {{step_id.var_name|random}}
_PREFIXED_PATTERN = re.compile(r"\{\{(step_\w+)\.(\w+)(?:\|random)?\}\}")

# {{var_name}} (simple, no dot)
_SIMPLE_PATTERN = re.compile(r"\{\{(\w+)\}\}")

# |random 修饰符
_RANDOM_PATTERN = re.compile(r"\{\{(\w+)\.(\w+)\|random\}\}")

# 内置函数: {{$now.TIMESTAMP}}, {{$random.hex(8)}}, {{$sequence.order}}
_BUILTIN_PATTERN = re.compile(r"\{\{(\$now)\.(\w+)\}\}")
_RANDOM_BUILTIN_PATTERN = re.compile(r"\{\{(\$random)\.(\w+)\((\d+)\)\}\}")
_SEQUENCE_PATTERN = re.compile(r"\{\{(\$sequence)\.(\w+)\}\}")


# 全局序列计数器
_sequence_counters: dict[str, int] = {}


def reset_sequences() -> None:
    """重置所有序列计数器"""
    _sequence_counters.clear()


# ─── 上下文 ────────────────────────────────────────────────────────────────────


class VariableContext:
    """单步骤的变量上下文"""

    def __init__(
        self,
        step_params: dict | None = None,
        user_variables: dict | None = None,
        step_variables: dict | None = None,
    ):
        """
        Args:
            step_params: 当前步骤的 params 注入变量（最高优先级）
            user_variables: 用户级变量池（is_login + CSV + globals）
            step_variables: 已执行的各步骤提取的变量 {step_id: {var_name: value}}
        """
        self.step_params = step_params or {}
        self.user_variables = user_variables or {}
        self.step_variables = step_variables or {}

    def lookup(self, var_name: str) -> Any:
        """无前缀查找：params → user_variables"""
        if var_name in self.step_params:
            return self.step_params[var_name]
        if var_name in self.user_variables:
            return self.user_variables[var_name]
        return None

    def lookup_step(self, step_id: str, var_name: str) -> Any:
        """带前缀查找：指定步骤的变量"""
        step_vars = self.step_variables.get(step_id, {})
        return step_vars.get(var_name)


# ─── 内置函数 ──────────────────────────────────────────────────────────────────


def _eval_builtin(name: str, func_name: str, arg: str = "") -> str:
    """评估内置函数"""
    if name == "$now":
        now = datetime.now()
        if func_name == "TIMESTAMP":
            return str(int(time.time() * 1000))
        elif func_name == "DATE":
            return now.strftime("%Y-%m-%d")
        elif func_name == "DATETIME":
            return now.strftime("%Y-%m-%d_%H-%M-%S")
        raise ConfigError(f"Unknown $now function: {func_name}")

    if name == "$random":
        n = int(arg) if arg else 8
        if func_name == "hex":
            return "".join(_random.choices("0123456789abcdef", k=n))
        if func_name == "digits":
            return "".join(_random.choices("0123456789", k=n))
        if func_name == "string":
            return "".join(_random.choices(_string.ascii_letters + _string.digits, k=n))
        raise ConfigError(f"Unknown $random function: {func_name}")

    if name == "$sequence":
        idx = _sequence_counters.get(func_name, 0) + 1
        _sequence_counters[func_name] = idx
        return str(idx)

    raise ConfigError(f"Unknown builtin function: {name}")


# ─── 占位符替换 ────────────────────────────────────────────────────────────────


def _resolve_value(
    value: Any, context: VariableContext, used_random: list[str]
) -> Any:
    """递归解析单个值中的占位符"""
    if isinstance(value, dict):
        return {k: _resolve_value(v, context, used_random) for k, v in value.items()}
    if isinstance(value, list):
        return [_resolve_value(v, context, used_random) for v in value]
    if not isinstance(value, str):
        return value

    result = str(value)

    # 内置函数
    result = _replace_builtins(result)

    # {{step_id.var_name|random}}
    def _random_replacer(m):
        step_id = m.group(1)
        var_name = m.group(2)
        val = context.lookup_step(step_id, var_name)
        if val is None:
            raise ConfigError(
                f"Variable '{{{{{step_id}.{var_name}|random}}}}' not found: "
                f"step '{step_id}' did not extract '{var_name}'"
            )
        if isinstance(val, list):
            if not val:
                raise ConfigError(
                    f"Random on empty list: '{{{{{step_id}.{var_name}|random}}}}'"
                )
            return str(_random.choice(val))
        used_random.append(f"{step_id}.{var_name}")
        return str(val)

    result = _RANDOM_PATTERN.sub(_random_replacer, result)

    # {{step_id.var_name}}
    def _prefixed_replacer(m):
        step_id = m.group(1)
        var_name = m.group(2)
        val = context.lookup_step(step_id, var_name)
        if val is None:
            raise ConfigError(
                f"Variable '{{{{{step_id}.{var_name}}}}}' not found: "
                f"step '{step_id}' did not extract '{var_name}'"
            )
        return str(_flatten(val))

    result = _PREFIXED_PATTERN.sub(_prefixed_replacer, result)

    # {{var_name}}
    def _simple_replacer(m):
        var_name = m.group(1)
        val = context.lookup(var_name)
        if val is None:
            raise ConfigError(f"Variable '{{{{{var_name}}}}}' not found in context")
        return str(_flatten(val))

    result = _SIMPLE_PATTERN.sub(_simple_replacer, result)

    return result


def _replace_builtins(text: str) -> str:
    """替换所有内置函数占位符"""
    # $now.TIMESTAMP, $now.DATE, $now.DATETIME
    def _now_replacer(m):
        return str(_eval_builtin("$now", m.group(2)))

    text = _BUILTIN_PATTERN.sub(_now_replacer, text)

    # $random.hex(N), $random.digits(N), $random.string(N)
    def _random_replacer(m):
        return str(_eval_builtin("$random", m.group(2), m.group(3)))

    text = _RANDOM_BUILTIN_PATTERN.sub(_random_replacer, text)

    # $sequence.name
    def _seq_replacer(m):
        return str(_eval_builtin("$sequence", m.group(2)))

    text = _SEQUENCE_PATTERN.sub(_seq_replacer, text)

    return text


def _flatten(val: Any) -> str | Any:
    """将非字符串值转为字符串（列表用逗号拼接）"""
    if isinstance(val, list):
        return ",".join(str(v) for v in val)
    return val


# ─── 公共 API ──────────────────────────────────────────────────────────────────


def resolve_variables(
    value: Any,
    context: VariableContext,
) -> tuple[Any, list[str]]:
    """解析值中的全部变量

    Args:
        value: 待解析的值（dict/list/str）
        context: 变量上下文

    Returns:
        (解析后的值, 使用了 |random 的变量名列表)
    """
    used_random: list[str] = []
    resolved = _resolve_value(value, context, used_random)
    return resolved, used_random
