"""HTML 报告渲染器 — Jinja2 模板 + 敏感字段脱敏

本模块负责:
1. 用 Jinja2 模板引擎将 JSON 报告数据渲染为 HTML
2. 敏感字段脱敏: 根据 globals.sensitive_fields 通配符匹配 → 替换为 ***
3. 输出为完整独立 HTML 文件（内嵌 CSS/JS/数据），无需外部依赖

脱敏规则:
    - 匹配 key 名: 如 "password" → ***（完全匹配）
    - 通配符: "*token*" 匹配任何含 "token" 的 key（如 "csrf_token", "accessToken"）
    - 不配置 sensitive_fields → 不脱敏
"""

import json as _json
import logging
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

    参数:
        report_data: generate_report() 返回的完整 JSON 报告数据
        template_dir: Jinja2 模板文件所在目录
        output_path: 输出 HTML 文件路径（父目录不存在则自动创建）
        sensitive_fields: 敏感字段列表（None 或不配置则跳过脱敏）

    执行流程:
        1. 若配置了敏感字段 → 递归脱敏报告数据
        2. 用 Jinja2 加载 report_template.html 模板
        3. 将 JSON 数据序列化后嵌入模板
        4. 渲染为完整自包含 HTML 文件
    """
    template_dir = Path(template_dir)
    output_path = Path(output_path)
    output_path.parent.mkdir(parents=True, exist_ok=True)

    # 脱敏处理（在渲染前完成，保证 JSON 和 HTML 一致）
    if sensitive_fields:
        report_data = _mask_sensitive(report_data, sensitive_fields)

    # Jinja2 环境配置
    env = Environment(
        loader=FileSystemLoader(str(template_dir)),
        autoescape=select_autoescape(["html"]),  # HTML 自动转义防 XSS
    )
    template = env.get_template("report_template.html")

    # 将报告数据序列化为 JSON 字符串（嵌入到模板的 <script> 标签中）
    data_json = _json.dumps(report_data, ensure_ascii=False, default=str)
    html = template.render(report=report_data, data_json=data_json)

    # 写入 HTML 文件
    with open(output_path, "w", encoding="utf-8") as f:
        f.write(html)

    logger.info("HTML report written: %s", output_path)


def _mask_sensitive(data: Any, fields: list[str]) -> Any:
    """递归脱敏敏感字段

    对 dict 遍历 key → 匹配 sensitive_fields 通配符 → 替换 value
    对 list 递归每个元素
    对其他类型原样返回
    """
    if isinstance(data, dict):
        return {k: _mask_value(k, v, fields) for k, v in data.items()}
    if isinstance(data, list):
        return [_mask_sensitive(item, fields) for item in data]
    return data


def _mask_value(key: str, value: Any, fields: list[str]) -> Any:
    """对 dict 的单个 key-value 值脱敏

    规则:
        - key 名匹配敏感字段 → value 替换为 "***"
        - value 是 dict/list → 递归脱敏
        - value 是 JSON 字符串 → 尝试解析后脱敏再序列化
    """
    # 检查 key 是否匹配敏感字段
    for field in fields:
        if _field_matches(field, key):
            return "***"

    # 递归处理嵌套结构
    if isinstance(value, (dict, list)):
        return _mask_sensitive(value, fields)

    # 对 JSON 字符串也尝试脱敏（防止嵌套 JSON）
    if isinstance(value, str):
        try:
            parsed = _json.loads(value)
            if isinstance(parsed, dict):
                masked = _mask_sensitive(parsed, fields)
                return _json.dumps(masked, ensure_ascii=False)
        except (_json.JSONDecodeError, TypeError):
            pass

    return value


def _field_matches(pattern: str, target: str) -> bool:
    """通配符匹配

    支持的模式:
        "password"     → 完全匹配（大小写不敏感）
        "*token*"      → 包含匹配（target 任意位置含 "token"）
        "token*"       → 前缀匹配
        "*Token"       → 后缀匹配
    """
    if pattern.startswith("*") and pattern.endswith("*"):
        # *token* → target 包含 "token"（忽略大小写）
        core = pattern[1:-1]
        return core.lower() in target.lower()
    if pattern.startswith("*"):
        # *Token → target 以 "Token" 结尾
        return target.lower().endswith(pattern[1:].lower())
    if pattern.endswith("*"):
        # token* → target 以 "token" 开头
        return target.lower().startswith(pattern[:-1].lower())
    # 完全匹配
    return pattern.lower() == target.lower()
