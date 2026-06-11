"""报告编排器 — JSON 序列化 + HTML 渲染协调"""

import json
import logging
import statistics
from datetime import datetime
from pathlib import Path
from typing import Any
from collections import defaultdict

from user_runner import UserResult, StepResult

logger = logging.getLogger(__name__)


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
    """生成 JSON 报告数据"""

    # ─── meta ──────────────────────────────────────────────────────────────────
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

    # ─── summary ───────────────────────────────────────────────────────────────
    total_users = len(results)
    success_users = sum(1 for r in results if r.status == "pass")
    failed_users = total_users - success_users
    pass_rate = round((success_users / total_users) * 100, 1) if total_users else 0

    total_requests = sum(r.total_steps for r in results)
    success_requests = sum(r.success_steps for r in results)
    failed_requests = total_requests - success_requests
    req_rate = round((success_requests / total_requests) * 100, 1) if total_requests else 0

    # 性能指标：仅首次调用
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

    rps = round(total_requests / duration, 2) if duration > 0 else 0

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

    # ─── error_distribution ─────────────────────────────────────────────────────
    error_dist = {"assertion_failures": 0, "timeouts": 0, "network_errors": 0, "server_errors_5xx": 0}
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

    # ─── users ─────────────────────────────────────────────────────────────────
    users_data = [_user_to_dict(u) for u in results]

    # ─── interface_stats ────────────────────────────────────────────────────────
    interface_stats = _calc_interface_stats(results)

    # ─── failures ───────────────────────────────────────────────────────────────
    failures = _collect_failures(results)

    # ─── dependency_chain ──────────────────────────────────────────────────────
    dep_chain = {"nodes": [], "broken_links": [], "total_skipped": 0}

    # ─── account_stats ─────────────────────────────────────────────────────────
    account_stats = pool_stats or {}

    # ─── environment ────────────────────────────────────────────────────────────
    import platform
    import sys
    import httpx, yaml, jinja2, jsonpath_ng, tenacity

    environment = {
        "hostname": platform.node(),
        "python": sys.version.split()[0],
        "os": platform.platform(),
        "dependencies": {
            "httpx": httpx.__version__,
            "pyyaml": yaml.__version__,
            "jinja2": jinja2.__version__,
            "jsonpath-ng": jsonpath_ng.__version__,
            "tenacity": tenacity.__version__,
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
    """写入 JSON 报告"""
    output_path.parent.mkdir(parents=True, exist_ok=True)
    with open(output_path, "w", encoding="utf-8") as f:
        json.dump(report_data, f, ensure_ascii=False, indent=2, default=str)
    logger.info("JSON report written: %s", output_path)


# ─── 辅助函数 ──────────────────────────────────────────────────────────────────


def _collect_first_attempt_times(results: list[UserResult]) -> list[float]:
    times: list[float] = []
    for u in results:
        for s in u.steps:
            if s.is_first_attempt and s.success:
                times.append(s.response_ms)
    return times


def _percentile(sorted_data: list[float], p: int) -> float:
    n = len(sorted_data)
    if n == 0:
        return 0
    k = (n - 1) * p / 100
    f = int(k)
    c = k - f
    if f + 1 < n:
        return round(sorted_data[f] + c * (sorted_data[f + 1] - sorted_data[f]), 1)
    return round(sorted_data[f], 1)


def _user_to_dict(user: UserResult) -> dict:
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
            {"type": a.detail.get("type", ""), "expected": a.detail.get("expected"),
             "actual": a.detail.get("actual"), "result": "pass" if a.passed else "fail"}
            for a in step.assertions
        ],
        "extracted": step.extracted,
        "retries": step.retries,
        "auto_relogin": step.auto_relogin,
    }


def _calc_interface_stats(results: list[UserResult]) -> list[dict]:
    groups: dict[str, list[float]] = defaultdict(list)
    counts: dict[str, dict] = defaultdict(lambda: {"total": 0, "success": 0, "failed": 0, "status_codes": defaultdict(int), "assertion_failures": 0, "timeouts": 0})

    for u in results:
        for s in u.steps:
            iface = s.interface or "unknown"
            counts[iface]["total"] += 1
            if s.success:
                counts[iface]["success"] += 1
                if s.is_first_attempt:
                    groups[iface].append(s.response_ms)
            else:
                counts[iface]["failed"] += 1
            counts[iface]["status_codes"][str(s.response_status)] += 1
            if s.response_status == 0:
                counts[iface]["timeouts"] += 1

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
            "avg_body_bytes": 0,
        })
    return stats


def _collect_failures(results: list[UserResult]) -> list[dict]:
    failures = []
    for u in results:
        for s in u.steps:
            if not s.success:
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
                    "response_summary": f"{s.response_status} {s.response_body[:200]}" if s.response_body else "N/A",
                    "variable_snapshot": {},
                    "auto_relogin_triggered": s.auto_relogin is not None,
                })
    return failures
