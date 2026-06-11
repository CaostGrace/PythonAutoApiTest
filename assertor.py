"""断言引擎 — 内置断言 + 自定义断言注册引用

本模块负责:
1. 7 种内置断言: status_code / jsonpath / contains / header / script / response_time / json_schema
2. 自定义断言注册表 (custom_assertions) + ref: 引用机制
3. 11 种操作符 (用于自定义断言): equals / not_null / is_empty / gt / lt / gte / lte / in_list / contains / regex / length_gt
4. negate: true 否定断言反转
5. 步骤级 asserts (覆盖) / asserts_append (追加)

断言执行规则:
    - asserts 列表按顺序依次执行
    - 任意一条失败 → 整体标记为失败
    - 所有断言都通过 → 步骤成功
"""

import json as _json
import logging
from pathlib import Path
from typing import Any

from jsonpath_ng import parse as jsonpath_parse

from http_client import HTTPResponse
from exceptions import ConfigError

logger = logging.getLogger(__name__)


# ═══════════════════════════════════════════════════════════════════════════════
# 操作符求值
# ═══════════════════════════════════════════════════════════════════════════════


def _eval_operator(value: Any, operator: str, expected: Any) -> bool:
    """根据操作符计算断言结果

    参数:
        value: 实际提取的值
        operator: 操作符名称
        expected: 期望值

    返回:
        True=通过, False=失败
    """
    if operator == "equals":
        return value == expected
    if operator == "not_null":
        return value is not None
    if operator == "is_empty":
        return value is None or value == "" or (
            isinstance(value, (list, dict)) and len(value) == 0
        )
    if operator == "gt":
        return float(value) > float(expected)
    if operator == "lt":
        return float(value) < float(expected)
    if operator == "gte":
        return float(value) >= float(expected)
    if operator == "lte":
        return float(value) <= float(expected)
    if operator == "in_list":
        return value in (expected if isinstance(expected, list) else [expected])
    if operator == "contains":
        return str(expected) in str(value)
    if operator == "regex":
        import re
        return bool(re.search(str(expected), str(value)))
    if operator == "length_gt":
        return isinstance(value, (list, str, dict)) and len(value) > int(expected)
    raise ConfigError(f"Unknown operator: '{operator}'")


# ═══════════════════════════════════════════════════════════════════════════════
# 内置断言函数
# ═══════════════════════════════════════════════════════════════════════════════


def _assert_status_code(response: HTTPResponse, expected: int) -> tuple[bool, str, dict]:
    """断言 HTTP 状态码"""
    actual = response.status_code
    passed = actual == expected
    detail = {"type": "status_code", "expected": expected, "actual": actual}
    return passed, f"status_code: {actual} == {expected}", detail


def _assert_jsonpath(response: HTTPResponse, expression: str, expected: Any) -> tuple[bool, str, dict]:
    """断言 JSONPath 表达式结果"""
    try:
        expr = jsonpath_parse(expression)
        matches = [m.value for m in expr.find(response.json())]
        actual = matches if len(matches) > 1 else (matches[0] if matches else None)
    except Exception:
        actual = None
    passed = actual == expected
    detail = {"type": "jsonpath", "expression": expression, "expected": expected, "actual": actual}
    return passed, f"jsonpath {expression}: {actual} == {expected}", detail


def _assert_contains(response: HTTPResponse, expected: str) -> tuple[bool, str, dict]:
    """断言响应体包含指定文本"""
    passed = expected in response.text
    detail = {"type": "contains", "expected": expected, "found": passed}
    return passed, f"contains '{expected}'", detail


def _assert_header(response: HTTPResponse, name: str, expected: str) -> tuple[bool, str, dict]:
    """断言响应头"""
    actual = response.headers.get(name, "")
    passed = actual == expected
    detail = {"type": "header", "name": name, "expected": expected, "actual": actual}
    return passed, f"header {name}: {actual} == {expected}", detail


def _assert_script(response: HTTPResponse, script: str) -> tuple[bool, str, dict]:
    """纯表达式断言（安全沙箱: 无 import/exec，仅 eval 表达式）
    
    暴露给表达式的变量: response, len, int, str, float, bool, list, dict, True, False, None
    """
    namespace = {
        "response": response,
        "len": len, "int": int, "str": str, "float": float,
        "bool": bool, "list": list, "dict": dict,
        "True": True, "False": False, "None": None,
    }
    try:
        result = eval(script, {"__builtins__": {}}, namespace)
        passed = bool(result)
    except Exception as e:
        passed = False
        detail = {"type": "script", "script": script, "error": str(e)}
        return False, f"script error: {e}", detail

    detail = {"type": "script", "script": script, "result": result}
    return passed, f"script: {result}", detail


def _assert_response_time(response: HTTPResponse, max_ms: int) -> tuple[bool, str, dict]:
    """断言响应时间"""
    passed = response.elapsed_ms <= max_ms
    detail = {"type": "response_time", "max_ms": max_ms, "actual_ms": response.elapsed_ms}
    return passed, f"response_time: {response.elapsed_ms:.0f}ms <= {max_ms}ms", detail


def _assert_json_schema(response: HTTPResponse, schema_path: str) -> tuple[bool, str, dict]:
    """断言响应符合 JSON Schema（引用外部 .json 文件）"""
    try:
        import jsonschema
        schema_file = Path(schema_path)
        if not schema_file.exists():
            raise ConfigError(f"JSON Schema file not found: {schema_path}")
        with open(schema_file, "r", encoding="utf-8") as f:
            schema = _json.load(f)
        instance = response.json()
        jsonschema.validate(instance=instance, schema=schema)
        return True, f"json_schema valid: {schema_path}", {"type": "json_schema", "schema": schema_path}
    except ImportError:
        raise ConfigError("jsonschema library required: pip install jsonschema")
    except Exception as e:
        detail = {"type": "json_schema", "schema": schema_path, "error": str(e)}
        return False, f"json_schema error: {e}", detail


# 内置断言函数注册表: {type_name: function}
_BUILTIN_ASSERTORS = {
    "status_code": _assert_status_code,
    "jsonpath": _assert_jsonpath,
    "contains": _assert_contains,
    "header": _assert_header,
    "script": _assert_script,
    "response_time": _assert_response_time,
    "json_schema": _assert_json_schema,
}


# ═══════════════════════════════════════════════════════════════════════════════
# 断言结果
# ═══════════════════════════════════════════════════════════════════════════════


class AssertionResult:
    """单条断言的执行结果"""
    def __init__(self, passed: bool, message: str, detail: dict):
        self.passed = passed      # 是否通过
        self.message = message    # 描述信息
        self.detail = detail      # 详细数据（type/expected/actual）


# ═══════════════════════════════════════════════════════════════════════════════
# 断言编排
# ═══════════════════════════════════════════════════════════════════════════════


def run_assertions(
    response: HTTPResponse,
    asserts: list[dict],
    custom_assertions: list[dict] | None = None,
    step_asserts: list[dict] | None = None,
    step_asserts_append: list[dict] | None = None,
) -> tuple[bool, list[AssertionResult]]:
    """执行全部断言并返回结果

    参数:
        response: HTTP 响应对象
        asserts: 接口级断言列表
        custom_assertions: 自定义断言注册表
        step_asserts: 步骤级覆盖断言（存在时完全替换接口 asserts）
        step_asserts_append: 步骤级追加断言（追加到接口 asserts 后面）

    返回:
        (全部通过?, 断言结果列表)

    断言确定逻辑:
        1. 若 step_asserts 非 None → 使用步骤断言（完全替换接口断言）
        2. 否则 → 使用接口 asserts
        3. 若 step_asserts_append 非 None → 追加到有效列表末尾
    """
    # 构建自定义断言查找表
    custom_map = _build_custom_map(custom_assertions or [])

    # 确定有效断言列表
    if step_asserts is not None:
        effective = list(step_asserts)  # 步骤覆盖
    else:
        effective = list(asserts or [])  # 接口默认
        if step_asserts_append:
            effective.extend(step_asserts_append)  # 追加

    results: list[AssertionResult] = []
    all_passed = True

    for assertion in effective:
        passed, msg, detail = _run_single(assertion, response, custom_map)
        results.append(AssertionResult(passed, msg, detail))
        if not passed:
            all_passed = False
            logger.warning("Assertion FAILED: %s", msg)
        else:
            logger.debug("Assertion PASSED: %s", msg)

    return all_passed, results


def _build_custom_map(custom_assertions: list[dict]) -> dict[str, dict]:
    """构建自定义断言注册表: {name: template_dict}"""
    cmap: dict[str, dict] = {}
    for ca in custom_assertions:
        name = ca.get("name", "")
        if not name:
            raise ConfigError("custom_assertions entry missing 'name'")
        cmap[name] = dict(ca)
    return cmap


def _run_single(
    assertion: dict,
    response: HTTPResponse,
    custom_map: dict[str, dict],
) -> tuple[bool, str, dict]:
    """执行单条断言（支持 ref 引用自定义断言）

    处理流程:
        1. 若含 ref 字段 → 从 custom_map 查找模板并与当前参数合并（参数覆盖）
        2. 根据 type 字段分发到对应的内置断言函数
        3. 若 negate: true → 反转结果
    """
    # ref 引用自定义断言: 查找模板并合并参数
    if "ref" in assertion:
        ref_name = assertion["ref"]
        template = custom_map.get(ref_name)
        if not template:
            raise ConfigError(f"Custom assertion '{ref_name}' not found in custom_assertions")
        merged = dict(template)
        # 允许引用时覆盖字段（如 expected, expression, operator）
        for key in ("expected", "expression", "operator", "max_ms", "schema", "script", "name"):
            if key in assertion:
                merged[key] = assertion[key]
        assertion = merged

    # 是否取反
    negate = assertion.get("negate", False)
    astype = assertion.get("type", "").lower()

    # 按 type 分发到内置断言函数
    if astype == "status_code":
        passed, msg, detail = _BUILTIN_ASSERTORS["status_code"](
            response, assertion.get("expected", 200)
        )
    elif astype == "jsonpath":
        passed, msg, detail = _BUILTIN_ASSERTORS["jsonpath"](
            response, assertion.get("expression", "$"), assertion.get("expected"),
        )
    elif astype == "contains":
        passed, msg, detail = _BUILTIN_ASSERTORS["contains"](
            response, assertion.get("expected", "")
        )
    elif astype == "header":
        passed, msg, detail = _BUILTIN_ASSERTORS["header"](
            response, assertion.get("name", ""), assertion.get("expected", ""),
        )
    elif astype == "script":
        passed, msg, detail = _BUILTIN_ASSERTORS["script"](
            response, assertion.get("script", "")
        )
    elif astype == "response_time":
        passed, msg, detail = _BUILTIN_ASSERTORS["response_time"](
            response, int(assertion.get("max_ms", 0))
        )
    elif astype == "json_schema":
        passed, msg, detail = _BUILTIN_ASSERTORS["json_schema"](
            response, assertion.get("schema", "")
        )
    else:
        # 非内置类型 → 按自定义断言处理（使用 operator + expression + expected）
        operator = assertion.get("operator", "equals")
        expression = assertion.get("expression", "$")
        expected = assertion.get("expected")

        # 用 JSONPath 提取实际值
        try:
            expr = jsonpath_parse(expression)
            matches = [m.value for m in expr.find(response.json())]
            value = matches if len(matches) > 1 else (matches[0] if matches else None)
        except Exception:
            value = None

        passed = _eval_operator(value, operator, expected)
        detail = {
            "type": astype, "expression": expression,
            "operator": operator, "expected": expected, "actual": value,
        }
        msg = f"custom {operator}: {value} {operator} {expected}"

    # 否定断言: 反转结果
    if negate:
        passed = not passed
        msg = f"NOT({msg})"

    return passed, msg, detail
