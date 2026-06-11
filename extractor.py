"""响应提取器 — JSONPath / 正则 / Header / 状态码 / Cookie

本模块负责从 HTTP 响应中提取变量，支持 5 种类型:
    - jsonpath:   从 JSON 响应体中提取（jsonpath-ng），数组结果保持 list 类型
    - regex:      从响应体文本中正则匹配，支持捕获组（group 参数，默认第 1 组）
    - header:     从响应头中提取指定字段
    - status_code: 提取 HTTP 状态码
    - cookie:     从 Set-Cookie 响应头中提取指定 Cookie 值

extract 规则 Schema (每项):
    {
        "name": "变量名",         # 必需，存储的变量名
        "type": "提取方式",       # 必需，jsonpath/regex/header/status_code/cookie
        "expression": "表达式",   # 除 status_code 外均必需
        "group": 1               # 可选，仅 regex 类型，捕获组序号，默认 1
    }
"""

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

    参数:
        response: 统一的 HTTPResponse 对象
        extract_rules: extract 规则列表

    返回:
        {变量名: 提取值} 的字典（提取失败时值为 None，不中断流程）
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
            # 根据 type 分发到对应的提取函数
            if extract_type == "jsonpath":
                value = _extract_jsonpath(response, expression)
            elif extract_type == "regex":
                value = _extract_regex(response, expression, group_num)
            elif extract_type == "header":
                value = _extract_header(response, expression)
            elif extract_type == "cookie":
                value = _extract_cookie(response, expression)
            elif extract_type == "html":
                selector = rule.get("selector", expression)
                attribute = rule.get("attribute", "text")
                multiple = rule.get("multiple", False)
                value = _extract_html(response, selector, attribute, multiple)
            elif extract_type == "status_code":
                value = response.status_code
            else:
                raise ConfigError(f"Unknown extract type: '{extract_type}'")

            result[name] = value
            logger.debug("extract %s = %s (type=%s)", name, _truncate(value), extract_type)

        except Exception as e:
            # 提取失败不中断流程，变量值设为 None
            logger.error("Failed to extract '%s': %s", name, e)
            result[name] = None

    return result


# ═══════════════════════════════════════════════════════════════════════════════
# 各类提取器实现
# ═══════════════════════════════════════════════════════════════════════════════


def _extract_jsonpath(response: HTTPResponse, expression: str) -> Any:
    """JSONPath 提取: 使用 jsonpath-ng 解析 JSON 响应体

    规则:
        - 单条匹配 → 返回值本身
        - 多条匹配 → 返回 [v1, v2, ...] 列表（供 |random 随机取值）
        - 无匹配 → None
    """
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
        return None  # 非 JSON 响应时静默返回 None


def _extract_regex(response: HTTPResponse, pattern: str, group: int) -> str | None:
    """正则提取: 在响应体文本中匹配正则表达式

    参数:
        response: HTTP 响应
        pattern: 正则表达式
        group: 捕获组序号（0=完整匹配）

    返回:
        匹配的字符串或 None
    """
    compiled = re.compile(pattern, re.DOTALL)
    match = compiled.search(response.text)
    if match:
        try:
            return match.group(group)
        except IndexError:
            return match.group(0)  # 捕获组不存在时返回完整匹配
    return None


def _extract_header(response: HTTPResponse, header_name: str) -> str | None:
    """从响应头提取指定字段的值"""
    return response.headers.get(header_name)


def _extract_cookie(response: HTTPResponse, cookie_name: str) -> str | None:
    """从 Set-Cookie 响应头中提取指定名称的 Cookie 值

    支持 Set-Cookie 的标准格式:
        Set-Cookie: JSESSIONID=abc123; Path=/; HttpOnly
        提取结果为 "abc123"
    """
    set_cookie = response.headers.get("Set-Cookie", "")
    if not set_cookie:
        return None
    # 匹配 cookie_name=value 模式（支持前导空格或分号分隔）
    pattern = re.compile(
        rf"(?:^|;)\s*{re.escape(cookie_name)}=([^;]+)", re.IGNORECASE
    )
    match = pattern.search(set_cookie)
    return match.group(1).strip() if match else None


def _extract_html(
    response: HTTPResponse,
    selector: str,
    attribute: str = "text",
    multiple: bool = False,
) -> str | list[str] | None:
    """从 HTML 响应中使用 CSS 选择器提取数据

    参数:
        response: HTTP 响应
        selector: CSS 选择器（如 input[name=_csrf]、div.error-msg）
        attribute: 提取的属性名（value/href/content）或 "text"（元素文本）。默认 "text"
        multiple: True 时返回所有匹配元素的列表

    返回:
        提取的字符串 / 列表 / None

    依赖: beautifulsoup4（可配合 lxml 加速，通过 globals.html_parser 配置）
    """
    try:
        from bs4 import BeautifulSoup
    except ImportError:
        raise ConfigError("beautifulsoup4 required for HTML extract: pip install beautifulsoup4")

    # 解析器选择: globals.html_parser 决定（默认 html.parser）
    parser = response.text  # placeholder for the line below
    # Use lxml if configured, otherwise default to html.parser

    try:
        soup = BeautifulSoup(response.text, "html.parser")
    except Exception:
        soup = BeautifulSoup(response.text, "html.parser")

    if multiple:
        elements = soup.select(selector)
        if attribute == "text":
            return [el.get_text(strip=True) for el in elements]
        return [el.get(attribute, "") for el in elements]

    el = soup.select_one(selector)
    if el is None:
        return None
    if attribute == "text":
        return el.get_text(strip=True)
    return el.get(attribute, "")


def _truncate(value: Any, max_len: int = 50) -> str:
    """截断显示长字符串（用于日志输出）"""
    s = str(value)
    if len(s) > max_len:
        return s[:max_len] + "..."
    return s
