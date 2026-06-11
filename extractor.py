"""响应提取器 — JSONPath / 正则 / Header / 状态码 / Cookie"""

import re
import logging
from typing import Any

from jsonpath_ng import parse as jsonpath_parse
from jsonpath_ng.exceptions import JsonPathParserError

from http_client import HTTPResponse
from exceptions import ConfigError

logger = logging.getLogger(__name__)


def extract_from_response(
    response: HTTPResponse,
    extract_rules: list[dict],
) -> dict[str, Any]:
    """从 HTTP 响应中提取变量

    Args:
        response: HTTP 响应对象
        extract_rules: extract 规则列表，每项 {name, type, expression[, group]}

    Returns:
        {变量名: 提取值} 的字典
    """
    result: dict[str, Any] = {}

    for rule in extract_rules:
        name = rule.get("name", "")
        extract_type = rule.get("type", "").lower()
        expression = rule.get("expression", "")
        group_num = int(rule.get("group", 1))

        if not name:
            raise ConfigError("extract rule missing 'name' field")

        try:
            if extract_type == "jsonpath":
                value = _extract_jsonpath(response, expression)
            elif extract_type == "regex":
                value = _extract_regex(response, expression, group_num)
            elif extract_type == "header":
                value = _extract_header(response, expression)
            elif extract_type == "cookie":
                value = _extract_cookie(response, expression)
            elif extract_type == "status_code":
                value = response.status_code
            else:
                raise ConfigError(f"Unknown extract type: '{extract_type}'")

            result[name] = value
            logger.debug("extract %s = %s (type=%s)", name, _truncate(value), extract_type)

        except Exception as e:
            logger.error("Failed to extract '%s': %s", name, e)
            result[name] = None

    return result


# ─── 各类提取器 ────────────────────────────────────────────────────────────────


def _extract_jsonpath(response: HTTPResponse, expression: str) -> Any:
    """JSONPath 提取"""
    try:
        expr = jsonpath_parse(expression)
        matches = expr.find(response.json())
        if not matches:
            return None
        values = [m.value for m in matches]
        return values if len(values) > 1 else values[0]
    except JsonPathParserError:
        raise ConfigError(f"Invalid JSONPath expression: '{expression}'")
    except Exception:
        # 非 JSON 响应时，尝试 regex 兜底
        return None


def _extract_regex(response: HTTPResponse, pattern: str, group: int) -> str | None:
    """正则提取"""
    compiled = re.compile(pattern, re.DOTALL)
    match = compiled.search(response.text)
    if match:
        try:
            return match.group(group)
        except IndexError:
            return match.group(0)
    return None


def _extract_header(response: HTTPResponse, header_name: str) -> str | None:
    """响应头提取"""
    return response.headers.get(header_name)


def _extract_cookie(response: HTTPResponse, cookie_name: str) -> str | None:
    """从 Set-Cookie 响应头提取指定名称的 Cookie 值"""
    set_cookie = response.headers.get("Set-Cookie", "")
    if not set_cookie:
        return None
    pattern = re.compile(rf"(?:^|;)\s*{re.escape(cookie_name)}=([^;]+)", re.IGNORECASE)
    match = pattern.search(set_cookie)
    return match.group(1).strip() if match else None


# ─── 辅助 ──────────────────────────────────────────────────────────────────────


def _truncate(value: Any, max_len: int = 50) -> str:
    s = str(value)
    if len(s) > max_len:
        return s[:max_len] + "..."
    return s
