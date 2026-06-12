"""报告编排器 — JSON 序列化 + HTML 渲染协调

本模块负责：
1. 从所有 UserResult 收集数据
2. 计算聚合统计（成功率、P50/P90/P99、RPS、错误分布等）
3. 性能指标仅统计每次 repeat 的首次成功调用，排除 retry/重登请求（避免超时数据污染百分位数）
4. 按附录 JSON Schema 输出 report.json
5. 提供给 html_reporter 渲染 HTML 报告

数据流：UserResult[] → generate_report() → dict → write_json_report() → report.json
"""

import json
import logging
import platform
import statistics
import sys as _sys
from datetime import datetime
from pathlib import Path
from typing import Any
from collections import defaultdict

from user_runner import UserResult, StepResult

logger = logging.getLogger(__name__)

# ── 依赖库版本号（顶层导入，失败时版本记为 unknown）──
try:
    import httpx
    _httpx_version = httpx.__version__
except ImportError:
    _httpx_version = "unknown"

try:
    import yaml
    _yaml_version = yaml.__version__
except ImportError:
    _yaml_version = "unknown"

try:
    import jinja2
    _jinja2_version = jinja2.__version__
except ImportError:
    _jinja2_version = "unknown"

try:
    import jsonpath_ng
    _jsonpath_ng_version = jsonpath_ng.__version__
except ImportError:
    _jsonpath_ng_version = "unknown"

try:
    import tenacity
    _tenacity_version = getattr(tenacity, "__version__", "unknown")
except ImportError:
    _tenacity_version = "unknown"


def generate_report(
    results: list[UserResult],
    plan_name: str,
    plan_file: str,
    start_time: datetime,
    end_time: datetime,
    interrupted: bool,
    command: str,
    framework_version: str,
    pool_stats: dict | None,
    threshold: float,
    total_batches: int,
    env_info: dict | None,
) -> dict:
    """生成 JSON 报告数据（按 Section 11 JSON Report Schema）

    参数:
        results: 所有用户的执行结果列表
        plan_name: 测试计划名称（test_plans 模式下为命名计划名）
        plan_file: YAML 配置文件路径
        start_time: 测试开始时间
        end_time: 测试结束时间
        interrupted: 是否被 Ctrl+C 提前中断
        command: 完整的启动命令行
        framework_version: 框架版本号
        pool_stats: 账号池统计信息
        threshold: 成功率阈值
        total_batches: 总批次数
        env_info: 环境信息（保留扩展）

    返回:
        符合 JSON Report Schema 的字典
    """
    # ═══ meta: 报告元信息 ═══
    # 计算测试总耗时
    duration = (end_time - start_time).total_seconds()
    meta = {
        "framework_version": framework_version,
        "plan_name": plan_name,
        "plan_file": plan_file,
        "start_time": start_time.isoformat(),
        "end_time": end_time.isoformat(),
        "duration_sec": round(duration, 1),
        "interrupted": interrupted,
        "command": command,
    }

    # ═══ summary: 概览统计 ═══
    # 用户维度统计
    total_users = len(results)
    success_users = sum(1 for r in results if r.status == "pass")
    failed_users = total_users - success_users
    pass_rate = round((success_users / total_users) * 100, 1) if total_users else 0

    # 请求维度统计
    total_requests = sum(r.total_steps for r in results)
    success_requests = sum(r.success_steps for r in results)
    failed_requests = total_requests - success_requests
    req_rate = round((success_requests / total_requests) * 100, 1) if total_requests else 0

    # ══ 性能指标：仅统计每次 repeat 的首次成功调用 ══
    # 排除 retry/重登产生的请求，避免超时重试数据污染百分位数
    first_times = _collect_first_attempt_times(results)
    if first_times:
        sorted_times = sorted(first_times)
        p50 = _percentile(sorted_times, 50)
        p90 = _percentile(sorted_times, 90)
        p99 = _percentile(sorted_times, 99)
        avg = round(statistics.mean(first_times), 1)
        min_t = round(min(first_times), 1)
        max_t = round(max(first_times), 1)
    else:
        avg = p50 = p90 = p99 = min_t = max_t = 0

    # 吞吐量：总请求数 / 总耗时
    rps = round(total_requests / duration, 2) if duration > 0 else 0

    # 结论：PASS or FAIL
    conclusion = "PASS" if pass_rate >= threshold else "FAIL"

    summary = {
        "total_users": total_users,
        "success_users": success_users,
        "failed_users": failed_users,
        "pass_rate": pass_rate,
        "total_requests": total_requests,
        "success_requests": success_requests,
        "failed_requests": failed_requests,
        "request_success_rate": req_rate,
        "avg_response_ms": avg,
        "p50_ms": p50,
        "p90_ms": p90,
        "p99_ms": p99,
        "min_response_ms": min_t,
        "max_response_ms": max_t,
        "rps": rps,
        "total_batches": total_batches,
        "threshold": threshold,
        "conclusion": conclusion,
    }

    # ═══ error_distribution: 错误分布 ═══
    # 按类型归类：断言失败 / 超时 / 网络错误 / 5xx 服务端错误
    error_dist = {
        "assertion_failures": 0,
        "timeouts": 0,
        "network_errors": 0,
        "server_errors_5xx": 0,
    }
    for u in results:
        for s in u.steps:
            if s.response_status >= 500:
                error_dist["server_errors_5xx"] += 1
            if s.response_status == 0:
                error_dist["timeouts"] += 1
            if not s.success and not s.assertions:
                error_dist["network_errors"] += 1
            if not s.success and s.assertions:
                error_dist["assertion_failures"] += 1

    # ═══ users: 用户详情列表 ═══
    users_data = [_user_to_dict(u) for u in results]

    # ═══ interface_stats: 接口级聚合统计 ═══
    interface_stats = _calc_interface_stats(results)

    # ═══ failures: 失败详情汇总 ═══
    failures = _collect_failures(results)

    # ═══ dependency_chain: 依赖链分析（当前为占位，后续扩展）═══
    dep_chain = {"nodes": [], "broken_links": [], "total_skipped": 0}

    # ═══ account_stats: 账号使用统计 ═══
    account_stats = pool_stats or {}

    # ═══ environment: 运行环境信息 ═══
    environment = {
        "hostname": platform.node(),
        "python": _sys.version.split()[0],
        "os": platform.platform(),
        "dependencies": {
            "httpx": _httpx_version,
            "pyyaml": _yaml_version,
            "jinja2": _jinja2_version,
            "jsonpath-ng": _jsonpath_ng_version,
            "tenacity": _tenacity_version,
        },
    }

    return {
        "meta": meta,
        "summary": summary,
        "error_distribution": error_dist,
        "users": users_data,
        "interface_stats": interface_stats,
        "failures": failures,
        "dependency_chain": dep_chain,
        "account_stats": account_stats,
        "environment": environment,
    }


def write_json_report(report_data: dict, output_path: Path) -> None:
    """将报告数据写入 JSON 文件

    参数:
        report_data: generate_report() 返回的字典
        output_path: 输出文件路径（父目录不存在则自动创建）
    """
    output_path.parent.mkdir(parents=True, exist_ok=True)
    with open(output_path, "w", encoding="utf-8") as f:
        json.dump(report_data, f, ensure_ascii=False, indent=2, default=str)
    logger.info("JSON report written: %s", output_path)


# ═══════════════════════════════════════════════════════════════════════════════
# 辅助函数
# ═══════════════════════════════════════════════════════════════════════════════


def _collect_first_attempt_times(results: list[UserResult]) -> list[float]:
    """收集所有首次成功调用的响应时间（毫秒）

    仅统计 is_first_attempt=True 且 success=True 的 StepResult，
    排除 retry 和 auto_relogin 重试的请求，保证 P99 等指标不被异常数据污染。
    """
    times: list[float] = []
    for u in results:
        for s in u.steps:
            if s.is_first_attempt and s.success:
                times.append(s.response_ms)
    return times


def _percentile(sorted_data: list[float], p: int) -> float:
    """计算百分位数（线性插值法）

    参数:
        sorted_data: 已排序的数据列表
        p: 百分位数值（如 50、90、99）

    返回:
        浮点数百分位值
    """
    n = len(sorted_data)
    if n == 0:
        return 0
    # 使用 (n-1) 方法计算索引
    k = (n - 1) * p / 100
    f = int(k)        # 整数部分
    c = k - f         # 小数部分
    if f + 1 < n:
        # 线性插值
        return round(sorted_data[f] + c * (sorted_data[f + 1] - sorted_data[f]), 1)
    return round(sorted_data[f], 1)


def _user_to_dict(user: UserResult) -> dict:
    """将 UserResult 对象转换为 JSON 可序列化的字典"""
    return {
        "username": user.username,
        "batch": user.batch,
        "login_status": user.login_status,
        "total_steps": user.total_steps,
        "success_steps": user.success_steps,
        "failed_steps": user.failed_steps,
        "duration_sec": round(user.duration_sec, 3),
        "avg_step_ms": round((user.duration_sec / user.total_steps) * 1000, 1) if user.total_steps else 0,
        "status": user.status,
        "steps": [_step_to_dict(s) for s in user.steps],
    }


def _step_to_dict(step: StepResult) -> dict:
    """将 StepResult 对象转换为 JSON 可序列化的字典"""
    return {
        "step_id": step.step_id,
        "interface": step.interface,
        "method": step.method,
        "url": step.url,
        "request_headers": step.request_headers,
        "request_body": step.request_body,
        "response_status": step.response_status,
        "response_headers": step.response_headers,
        "response_body": step.response_body,
        "response_ms": round(step.response_ms, 1),
        "assertions": [
            {
                "type": a.detail.get("type", ""),
                "expected": a.detail.get("expected"),
                "actual": a.detail.get("actual"),
                "result": "pass" if a.passed else "fail",
            }
            for a in step.assertions
        ],
        "extracted": step.extracted,
        "retries": step.retries,
        "auto_relogin": step.auto_relogin,
    }


def _calc_interface_stats(results: list[UserResult]) -> list[dict]:
    """计算接口级聚合统计

    对每个接口汇总：请求总数、成功/失败数、成功率、响应时间分布（avg/min/max/P50/P90/P99）、
    状态码分布、断言失败数、超时数。

    性能指标仅计入 is_first_attempt=True 的调用。
    """
    # 性能数据分组（仅首次调用）
    groups: dict[str, list[float]] = defaultdict(list)
    # 计数数据
    counts: dict[str, dict] = defaultdict(
        lambda: {
            "total": 0, "success": 0, "failed": 0,
            "status_codes": defaultdict(int),
            "assertion_failures": 0, "timeouts": 0,
        }
    )

    # 遍历所有结果，按接口名聚合
    for u in results:
        for s in u.steps:
            iface = s.interface or "unknown"
            counts[iface]["total"] += 1
            if s.success:
                counts[iface]["success"] += 1
                # 仅首次成功调用计入性能统计
                if s.is_first_attempt:
                    groups[iface].append(s.response_ms)
            else:
                counts[iface]["failed"] += 1
            # 状态码分布
            counts[iface]["status_codes"][str(s.response_status)] += 1
            # 超时计数
            if s.response_status == 0:
                counts[iface]["timeouts"] += 1

    # 构建输出列表
    stats = []
    for iface, cnt in counts.items():
        total = cnt["total"]
        success_c = cnt["success"]
        times = groups.get(iface, [])
        sorted_times = sorted(times) if times else []
        stats.append({
            "interface": iface,
            "total": total,
            "success": success_c,
            "failed": cnt["failed"],
            "success_rate": round((success_c / total) * 100, 1) if total else 0,
            "avg_ms": round(statistics.mean(times), 1) if times else 0,
            "min_ms": round(min(times), 1) if times else 0,
            "max_ms": round(max(times), 1) if times else 0,
            "p50_ms": _percentile(sorted_times, 50),
            "p90_ms": _percentile(sorted_times, 90),
            "p99_ms": _percentile(sorted_times, 99),
            "status_codes": dict(cnt["status_codes"]),
            "assertion_failures": cnt["assertion_failures"],
            "timeouts": cnt["timeouts"],
            "avg_body_bytes": 0,  # 后续可扩展：计算平均响应体大小
        })
    return stats


def _collect_failures(results: list[UserResult]) -> list[dict]:
    """收集所有失败步骤的详情

    失败类型分类逻辑:
        - response_status == 0 且含 "timeout" → timeout
        - response_status == 0 其他 → network_error
        - response_status >= 500 → server_error
        - 有断言且未全部通过 → assertion_failure
        - 其他 → http_error
    """
    failures = []
    for u in results:
        for s in u.steps:
            if not s.success:
                # 推断失败类型
                ftype = "http_error"
                if s.response_status == 0:
                    ftype = "timeout" if "timeout" in s.response_body.lower() else "network_error"
                elif s.response_status >= 500:
                    ftype = "server_error"
                elif any(not a.passed for a in s.assertions):
                    ftype = "assertion_failure"

                failures.append({
                    "user": u.username,
                    "step_id": s.step_id,
                    "interface": s.interface,
                    "type": ftype,
                    "reason": "",
                    "request_summary": f"{s.method} {s.url}",
                    "response_summary": (
                        f"{s.response_status} {s.response_body[:200]}"
                        if s.response_body else "N/A"
                    ),
                    "variable_snapshot": {},  # 后续可扩展：失败时的变量池快照
                    "auto_relogin_triggered": s.auto_relogin is not None,
                })
    return failures
