"""变量解析引擎 — 占位符解析、作用域链、内置函数

本模块负责:
1. 解析三种占位符语法: {{var_name}} / {{step_id.var_name}} / {{step_id.var_name|random}}
2. 实现上下文查找链: step_params → user_variables → step_variables
3. |random 修饰符: 列表随机取值，空列表报错
4. 内置函数: $now(TIMESTAMP/DATE/DATETIME), $random(hex/digits/string), $sequence(name)
5. 每次 repeat 执行前独立解析（保证 random 和内置函数每次取新值）
6. retry 重试时重新解析所有变量

正则模式说明:
    {{var_name}}               → _SIMPLE_PATTERN
    {{step_id.var_name}}       → _PREFIXED_PATTERN (无 |random)
    {{step_id.var_name|random}} → _RANDOM_PATTERN
    {{$now.TIMESTAMP}}        → _BUILTIN_PATTERN
    {{$random.hex(8)}}         → _RANDOM_BUILTIN_PATTERN
    {{$sequence.order}}        → _SEQUENCE_PATTERN
"""

import re
import random as _random
import string as _string
import time
import logging
from datetime import datetime
from typing import Any

from exceptions import ConfigError

logger = logging.getLogger(__name__)

# ═══════════════════════════════════════════════════════════════════════════════
# 正则模式（编译为 re.Pattern 提高性能）
# ═══════════════════════════════════════════════════════════════════════════════

# {{step_id.var_name}} — 带步骤前缀的普通引用
_PREFIXED_PATTERN = re.compile(r"\{\{(step_\w+)\.(\w+)(?:\|random)?\}\}")

# {{var_name}} — 无前缀简单引用
_SIMPLE_PATTERN = re.compile(r"\{\{(\w+)\}\}")

# {{dict_key.sub_key}} — dict 子键引用（非 step_ 前缀的 xxx.yyy）
_DICT_KEY_PATTERN = re.compile(r"\{\{(?P<dict_key>\w+)\.(?P<sub_key>\w+)(?:\|random)?\}\}")

# {{step_id.var_name|random}} — 带 |random 修饰符的引用
_RANDOM_PATTERN = re.compile(r"\{\{(\w+)\.(\w+)\|random\}\}")

# {{$now.TIMESTAMP}} / {{$now.DATE}} / {{$now.DATETIME}}
_BUILTIN_PATTERN = re.compile(r"\{\{(\$now)\.(\w+)\}\}")

# {{$random.hex(16)}} / {{$random.digits(6)}} / {{$random.string(8)}}
_RANDOM_BUILTIN_PATTERN = re.compile(r"\{\{(\$random)\.(\w+)\((\d+)\)\}\}")

# {{$sequence.order}} — 全局递增序号
_SEQUENCE_PATTERN = re.compile(r"\{\{(\$sequence)\.(\w+)\}\}")


# ═══════════════════════════════════════════════════════════════════════════════
# 全局序列计数器（跨用户共享）
# ═══════════════════════════════════════════════════════════════════════════════

_sequence_counters: dict[str, int] = {}


def reset_sequences() -> None:
    """重置所有序列计数器（每次测试启动时调用）"""
    _sequence_counters.clear()


# ═══════════════════════════════════════════════════════════════════════════════
# 变量上下文
# ═══════════════════════════════════════════════════════════════════════════════


class VariableContext:
    """单次变量解析的上下文容器

    查找优先级（由高到低）:
        1. step_params: 当前步骤 params 注入的变量（覆盖同名变量）
        2. user_variables: 用户级变量池（is_login 提升 + CSV 注入 + globals 注入）
        3. step_variables: 已执行步骤提取的变量（仅通过 {{step_id.var}} 显式引用）
    """

    def __init__(
        self,
        step_params: dict | None = None,
        user_variables: dict | None = None,
        step_variables: dict | None = None,
    ):
        self.step_params = step_params or {}
        self.user_variables = user_variables or {}
        self.step_variables = step_variables or {}

    def lookup(self, var_name: str) -> Any:
        """无前缀查找: 按优先级在 params → user_variables 中查找"""
        if var_name in self.step_params:
            return self.step_params[var_name]
        if var_name in self.user_variables:
            return self.user_variables[var_name]
        return None

    def lookup_step(self, step_id: str, var_name: str) -> Any:
        """带步骤前缀查找: 在指定步骤的变量中查找"""
        step_vars = self.step_variables.get(step_id, {})
        return step_vars.get(var_name)


# ═══════════════════════════════════════════════════════════════════════════════
# 内置函数求值
# ═══════════════════════════════════════════════════════════════════════════════


def _eval_builtin(name: str, func_name: str, arg: str = "") -> str:
    """根据内置函数名求值

    参数:
        name: 函数类别 ($now / $random / $sequence)
        func_name: 子功能名 (TIMESTAMP / hex / order 等)
        arg: 参数（如 $random.hex(16) 中的 16）

    返回:
        求值后的字符串
    """
    if name == "$now":
        # 时间类函数
        now = datetime.now()
        if func_name == "TIMESTAMP":
            return str(int(time.time() * 1000))      # Unix 毫秒时间戳
        elif func_name == "DATE":
            return now.strftime("%Y-%m-%d")          # 日期
        elif func_name == "DATETIME":
            return now.strftime("%Y-%m-%d_%H-%M-%S") # 日期时间
        raise ConfigError(f"Unknown $now function: {func_name}")

    if name == "$random":
        # 随机字符串函数
        n = int(arg) if arg else 8
        if func_name == "hex":
            return "".join(_random.choices("0123456789abcdef", k=n))
        if func_name == "digits":
            return "".join(_random.choices("0123456789", k=n))
        if func_name == "string":
            return "".join(_random.choices(_string.ascii_letters + _string.digits, k=n))
        raise ConfigError(f"Unknown $random function: {func_name}")

    if name == "$sequence":
        # 全局递增计数器
        idx = _sequence_counters.get(func_name, 0) + 1
        _sequence_counters[func_name] = idx
        return str(idx)

    raise ConfigError(f"Unknown builtin function: {name}")


# ═══════════════════════════════════════════════════════════════════════════════
# 占位符替换核心逻辑
# ═══════════════════════════════════════════════════════════════════════════════


def _resolve_value(
    value: Any, context: VariableContext, used_random: list[str]
) -> Any:
    """递归解析单个值中的所有占位符

    参数:
        value: 待解析的值（可能是 dict / list / str）
        context: 变量上下文
        used_random: 输出参数，收集使用了 |random 的变量名

    返回:
        解析后的值（类型与输入对应）
    """
    # 递归处理 dict
    if isinstance(value, dict):
        return {k: _resolve_value(v, context, used_random) for k, v in value.items()}
    # 递归处理 list
    if isinstance(value, list):
        return [_resolve_value(v, context, used_random) for v in value]
    # 非字符串直接返回
    if not isinstance(value, str):
        return value

    result = str(value)

    # ══ 步骤 1: 替换内置函数 ══
    result = _replace_builtins(result)

    # ══ 步骤 2: 替换 {{step_id.var_name|random}} ══
    def _random_replacer(m):
        step_id = m.group(1)   # 步骤 ID
        var_name = m.group(2)  # 变量名
        val = context.lookup_step(step_id, var_name)
        if val is None:
            raise ConfigError(
                f"Variable '{{{{{step_id}.{var_name}|random}}}}' not found: "
                f"step '{step_id}' did not extract '{var_name}'"
            )
        # 若为列表，随机选一项；否则返回原值
        if isinstance(val, list):
            if not val:
                raise ConfigError(
                    f"Random on empty list: '{{{{{step_id}.{var_name}|random}}}}'"
                )
            return str(_random.choice(val))
        used_random.append(f"{step_id}.{var_name}")
        return str(val)

    result = _RANDOM_PATTERN.sub(_random_replacer, result)

    # ══ 步骤 3: 替换 {{step_id.var_name}} ══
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

    # ══ 步骤 3.5: 替换 {{dict_key.sub_key}}（非 step_ 前缀的 dict 子键引用） ══
    def _dict_key_replacer(m):
        dict_key = m.group("dict_key")
        sub_key = m.group("sub_key")
        val = context.lookup(dict_key)
        if val is None or not isinstance(val, dict):
            raise ConfigError(
                f"Variable '{{{{{dict_key}.{sub_key}}}}}' not found: "
                f"'{dict_key}' is not a dict in context"
            )
        if sub_key not in val:
            raise ConfigError(f"Dict key '{sub_key}' not found in '{{{dict_key}}}'")
        return str(_flatten(val[sub_key]))

    # 注意: 需要排除已被 step_xxx.var 匹配的引用（PREFIXED_PATTERN 已处理）
    def _dict_filter_replacer(m):
        if m.group("dict_key").startswith("step_"):
            return m.group(0)  # 已经被 PREFIXED_PATTERN 处理了，跳过
        return _dict_key_replacer(m)

    result = _DICT_KEY_PATTERN.sub(_dict_filter_replacer, result)

    # ══ 步骤 4: 替换 {{var_name}} ══
    def _simple_replacer(m):
        var_name = m.group(1)
        val = context.lookup(var_name)
        if val is None:
            raise ConfigError(f"Variable '{{{{{var_name}}}}}' not found in context")
        return str(_flatten(val))

    result = _SIMPLE_PATTERN.sub(_simple_replacer, result)

    return result


def _replace_builtins(text: str) -> str:
    """替换所有内置函数占位符（$now, $random, $sequence）"""
    # $now 函数
    text = _BUILTIN_PATTERN.sub(lambda m: str(_eval_builtin("$now", m.group(2))), text)

    # $random 函数
    text = _RANDOM_BUILTIN_PATTERN.sub(
        lambda m: str(_eval_builtin("$random", m.group(2), m.group(3))), text
    )

    # $sequence 函数
    text = _SEQUENCE_PATTERN.sub(
        lambda m: str(_eval_builtin("$sequence", m.group(2))), text
    )

    return text


def _flatten(val: Any) -> str | Any:
    """将值展平为字符串（列表用逗号连接）"""
    if isinstance(val, list):
        return ",".join(str(v) for v in val)
    return val


# ═══════════════════════════════════════════════════════════════════════════════
# 公共 API
# ═══════════════════════════════════════════════════════════════════════════════


def resolve_variables(
    value: Any,
    context: VariableContext,
) -> tuple[Any, list[str]]:
    """解析任意值中的全部占位符变量

    参数:
        value: 待解析的值（dict/list/str，递归处理嵌套结构）
        context: 变量上下文

    返回:
        (解析后的值, 使用了 |random 的变量名列表)
    """
    used_random: list[str] = []
    resolved = _resolve_value(value, context, used_random)
    return resolved, used_random
