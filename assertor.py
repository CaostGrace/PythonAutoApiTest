"""断言引擎 — 内置断言 + 自定义断言注册引用"""

import json
import logging
from pathlib import Path
from typing import Any

from jsonpath_ng import parse as jsonpath_parse

from http_client import HTTPResponse
from exceptions import ConfigError

logger = logging.getLogger(__name__)

# ─── 操作符 ────────────────────────────────────────────────────────────────────


def _eval_operator(value: Any, operator: str, expected: Any) -> bool:
    """评估操作符"""
    if operator == "equals":
        return value == expected
    if operator == "not_null":
        return value is not None
    if operator == "is_empty":
        return value is None or value == "" or (isinstance(value, (list, dict)) and len(value) == 0)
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


# ─── 内置断言 ──────────────────────────────────────────────────────────────────


def _assert_status_code(response: HTTPResponse, expected: int) -> tuple[bool, str, dict]:
    actual = response.status_code
    passed = actual == expected
    detail = {"type": "status_code", "expected": expected, "actual": actual}
    return passed, f"status_code: {actual} == {expected}", detail


def _assert_jsonpath(response: HTTPResponse, expression: str, expected: Any) -> tuple[bool, str, dict]:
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
    passed = expected in response.text
    detail = {"type": "contains", "expected": expected, "found": passed}
    return passed, f"contains '{expected}'", detail


def _assert_header(response: HTTPResponse, name: str, expected: str) -> tuple[bool, str, dict]:
    actual = response.headers.get(name, "")
    passed = actual == expected
    detail = {"type": "header", "name": name, "expected": expected, "actual": actual}
    return passed, f"header {name}: {actual} == {expected}", detail


def _assert_script(response: HTTPResponse, script: str) -> tuple[bool, str, dict]:
    """纯表达式断言（无 import/exec，仅求值表达式）"""
    # 安全沙箱：仅暴露 response 对象和内置函数
    namespace = {
        "response": response,
        "len": len,
        "int": int,
        "str": str,
        "float": float,
        "bool": bool,
        "list": list,
        "dict": dict,
        "True": True,
        "False": False,
        "None": None,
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
    passed = response.elapsed_ms <= max_ms
    detail = {"type": "response_time", "max_ms": max_ms, "actual_ms": response.elapsed_ms}
    return passed, f"response_time: {response.elapsed_ms:.0f}ms <= {max_ms}ms", detail


def _assert_json_schema(response: HTTPResponse, schema_path: str) -> tuple[bool, str, dict]:
    """JSON Schema 校验（引用外部文件）"""
    try:
        import jsonschema
        schema_file = Path(schema_path)
        if not schema_file.exists():
            raise ConfigError(f"JSON Schema file not found: {schema_path}")
        with open(schema_file, "r", encoding="utf-8") as f:
            schema = json.load(f)
        instance = response.json()
        jsonschema.validate(instance=instance, schema=schema)
        return True, f"json_schema valid: {schema_path}", {"type": "json_schema", "schema": schema_path}
    except ImportError:
        raise ConfigError("jsonschema library required for json_schema assertion: pip install jsonschema")
    except Exception as e:
        detail = {"type": "json_schema", "schema": schema_path, "error": str(e)}
        return False, f"json_schema error: {e}", detail


# ─── 断言编排 ──────────────────────────────────────────────────────────────────


_BUILTIN_ASSERTORS = {
    "status_code": _assert_status_code,
    "jsonpath": _assert_jsonpath,
    "contains": _assert_contains,
    "header": _assert_header,
    "script": _assert_script,
    "response_time": _assert_response_time,
    "json_schema": _assert_json_schema,
}


class AssertionResult:
    """单条断言结果"""
    def __init__(self, passed: bool, message: str, detail: dict):
        self.passed = passed
        self.message = message
        self.detail = detail


def run_assertions(
    response: HTTPResponse,
    asserts: list[dict],
    custom_assertions: list[dict] | None = None,
    step_asserts: list[dict] | None = None,
    step_asserts_append: list[dict] | None = None,
) -> tuple[bool, list[AssertionResult]]:
    """执行全部断言

    Args:
        response: HTTP 响应
        asserts: 接口定义的断言列表
        custom_assertions: 自定义断言注册表
        step_asserts: 步骤级覆盖断言（完全替换接口的 asserts）
        step_asserts_append: 步骤级追加断言

    Returns:
        (全部通过?, 断言结果列表)
    """
    custom_map = _build_custom_map(custom_assertions or [])

    # 确定有效断言列表
    if step_asserts is not None:
        # 步骤级覆盖
        effective = list(step_asserts)
    else:
        effective = list(asserts or [])
        if step_asserts_append:
            effective.extend(step_asserts_append)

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
    """构建自定义断言注册表 {name: template}"""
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
    """执行单条断言（支持 ref 引用自定义断言）"""
    # ref 引用
    if "ref" in assertion:
        ref_name = assertion["ref"]
        template = custom_map.get(ref_name)
        if not template:
            raise ConfigError(f"Custom assertion '{ref_name}' not found in custom_assertions")
        merged = dict(template)
        # 参数覆盖
        for key in ("expected", "expression", "operator", "max_ms", "schema", "script", "name"):
            if key in assertion:
                merged[key] = assertion[key]
        assertion = merged

    negate = assertion.get("negate", False)
    astype = assertion.get("type", "").lower()

    if astype == "status_code":
        passed, msg, detail = _BUILTIN_ASSERTORS["status_code"](
            response, assertion.get("expected", 200)
        )
    elif astype == "jsonpath":
        passed, msg, detail = _BUILTIN_ASSERTORS["jsonpath"](
            response,
            assertion.get("expression", "$"),
            assertion.get("expected"),
        )
    elif astype == "contains":
        passed, msg, detail = _BUILTIN_ASSERTORS["contains"](
            response, assertion.get("expected", "")
        )
    elif astype == "header":
        passed, msg, detail = _BUILTIN_ASSERTORS["header"](
            response,
            assertion.get("name", ""),
            assertion.get("expected", ""),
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
        # 自定义断言的 type 可能不是内置类型名
        operator = assertion.get("operator", "equals")
        expression = assertion.get("expression", "$")
        expected = assertion.get("expected")

        # 先用 jsonpath 提取值
        try:
            expr = jsonpath_parse(expression)
            matches = [m.value for m in expr.find(response.json())]
            value = matches if len(matches) > 1 else (matches[0] if matches else None)
        except Exception:
            value = None
        passed = _eval_operator(value, operator, expected)
        detail = {
            "type": astype,
            "expression": expression,
            "operator": operator,
            "expected": expected,
            "actual": value,
        }
        msg = f"custom {operator}: {value} {operator} {expected}"

    if negate:
        passed = not passed
        msg = f"NOT({msg})"

    return passed, msg, detail
