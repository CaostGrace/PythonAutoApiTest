"""HTML 报告渲染器 — Jinja2 模板 + 脱敏"""

import json
import logging
import re
from pathlib import Path
from typing import Any

from jinja2 import Environment, FileSystemLoader, select_autoescape

logger = logging.getLogger(__name__)


def render_html_report(
    report_data: dict,
    template_dir: str | Path,
    output_path: str | Path,
    sensitive_fields: list[str] | None = None,
) -> None:
    """渲染 HTML 报告

    Args:
        report_data: JSON 报告数据
        template_dir: Jinja2 模板目录
        output_path: 输出 HTML 文件路径
        sensitive_fields: 敏感字段列表（支持通配符）
    """
    template_dir = Path(template_dir)
    output_path = Path(output_path)
    output_path.parent.mkdir(parents=True, exist_ok=True)

    # 脱敏
    if sensitive_fields:
        report_data = _mask_sensitive(report_data, sensitive_fields)

    # Jinja2 环境
    env = Environment(
        loader=FileSystemLoader(str(template_dir)),
        autoescape=select_autoescape(["html"]),
    )
    template = env.get_template("report_template.html")

    # 嵌入 JSON 数据
    data_json = json.dumps(report_data, ensure_ascii=False, default=str)
    html = template.render(report=report_data, data_json=data_json)

    with open(output_path, "w", encoding="utf-8") as f:
        f.write(html)

    logger.info("HTML report written: %s", output_path)


def _mask_sensitive(data: Any, fields: list[str]) -> Any:
    """递归脱敏敏感字段"""
    if isinstance(data, dict):
        return {
            k: _mask_value(k, v, fields) for k, v in data.items()
        }
    if isinstance(data, list):
        return [_mask_sensitive(item, fields) for item in data]
    if isinstance(data, str):
        # 检查字符串本身是否包含敏感模式
        for field in fields:
            if _field_matches(field, data):
                return _mask_sensitive_str(data, fields)
    return data


def _mask_value(key: str, value: Any, fields: list[str]) -> Any:
    """对 dict 的值脱敏"""
    if isinstance(value, str):
        for field in fields:
            if _field_matches(field, key):
                return "***"
            if _field_matches(field, value):
                return _mask_sensitive_str(value, fields)
    if isinstance(value, (dict, list)):
        return _mask_sensitive(value, fields)
    return value


def _field_matches(pattern: str, target: str) -> bool:
    """通配符匹配（* 匹配任意字符）"""
    if pattern.startswith("*") and pattern.endswith("*"):
        core = pattern[1:-1]
        return core.lower() in target.lower()
    if pattern.startswith("*"):
        return target.lower().endswith(pattern[1:].lower())
    if pattern.endswith("*"):
        return target.lower().startswith(pattern[:-1].lower())
    return pattern.lower() == target.lower()


def _mask_sensitive_str(text: str, fields: list[str]) -> str:
    """对字符串内容进行脱敏"""
    import json as _json
    try:
        parsed = _json.loads(text)
        if isinstance(parsed, dict):
            masked = _mask_sensitive(parsed, fields)
            return _json.dumps(masked, ensure_ascii=False)
    except (json.JSONDecodeError, TypeError):
        pass
    return text
