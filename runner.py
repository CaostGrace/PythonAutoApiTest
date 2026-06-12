"""API 自动化测试框架 — 命令行入口

本模块是框架的启动入口，负责：
1. 解析命令行参数（argparse）
2. 加载并校验 YAML 配置（config_loader）
3. 初始化账号池（account_pool）
4. 启动批次调度引擎（executor）执行测试
5. 生成 HTML + JSON 双格式报告（reporter + html_reporter）
6. 根据成功率阈值返回退出码（0=通过, 1=失败）

运行方式:
    python runner.py                              # 默认参数
    python runner.py --plan examples/plan.yaml --plan-name smoke_test
    python runner.py --list-plans                 # 列出可用计划
    python runner.py --list-plans --json          # JSON 格式列出计划
"""

import argparse
import asyncio
import json
import logging
import sys
from datetime import datetime
from pathlib import Path

# 导入框架核心模块
from config_loader import load_config, list_plans  # 配置加载与校验
from account_pool import AccountPool                # 账号池管理
from executor import BatchExecutor                  # 批次调度引擎
from reporter import generate_report, write_json_report  # 报告生成
from html_reporter import render_html_report        # HTML 报告渲染
from logger import setup_logging                    # 日志配置

# 获取本模块 logger
logger = logging.getLogger("runner")


def parse_args() -> argparse.Namespace:
    """解析命令行参数

    返回包含所有参数值的 argparse.Namespace 对象。
    特殊处理 --list-plans --json：先 parse_known_args 提取 --list-plans，
    若存在则跳过后续非 plan 相关参数的必填校验。
    """
    parser = argparse.ArgumentParser(
        description="API Automation Test Framework — YAML 驱动的接口自动化测试工具",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )

    # ── 核心参数 ──
    parser.add_argument("--plan", default="./plan.yaml",
                        help="测试计划 YAML 文件路径（默认 ./plan.yaml）")
    parser.add_argument("--plan-name", default=None,
                        help="指定 test_plans 中的命名计划（不指定则取第一个）")

    # ── 计划列表 ──
    parser.add_argument("--list-plans", action="store_true",
                        help="列出所有可用计划并退出（不执行测试）")
    parser.add_argument("--json", action="store_true", dest="list_json",
                        help="配合 --list-plans 以 JSON 格式输出（供脚本消费）")

    # ── 账号 ──
    parser.add_argument("--accounts", default="./accounts.csv",
                        help="账号 CSV 文件路径（默认 ./accounts.csv）")

    # ── 执行控制 ──
    parser.add_argument("--rounds", type=int, default=1,
                        help="总执行轮次，每轮有 --concurrency 个虚拟用户并发（总用户数 = rounds × concurrency）")
    parser.add_argument("--concurrency", type=int, default=1,
                        help="每批次并发虚拟用户数（默认 1）")
    parser.add_argument("--ramp-up", type=float, default=0,
                        help="斜坡启动间隔秒数，每启动一个用户后等待 N 秒（默认 0）")

    # ── 报告 ──
    parser.add_argument("--report-dir", default="./reports",
                        help="报告输出目录（默认 ./reports）")
    parser.add_argument("--success-threshold", type=float, default=95.0,
                        help="成功率阈值 0-100（默认 95）")

    # ── 日志与环境覆盖 ──
    parser.add_argument("--log-level", default="INFO",
                        choices=["DEBUG", "INFO", "WARNING"],
                        help="日志级别（默认 INFO）")
    parser.add_argument("--env", action="append", dest="env_pairs", default=[],
                        help="覆盖 globals 值，格式 key=value（可重复使用）")
    parser.add_argument("--env-overrides", default=None,
                        help="JSON 格式的环境覆盖（供 CI/CD 工具传入）")

    # 先做预解析：如果只是 --list-plans，不要求完整的执行参数
    parsed_args = parser.parse_args()
    return parsed_args


async def main():
    """异步主函数：协调整体执行流程"""
    args = parse_args()

    # ── 步骤 1: 加载并校验 YAML 配置 ──
    # --list-plans 模式下不指定 plan_name，由 config_loader 自动取第一个
    data = load_config(
        plan_path=args.plan,
        plan_name=args.plan_name if not args.list_plans else None,
        env_kv_pairs=args.env_pairs if args.env_pairs else None,
        env_overrides_json=args.env_overrides if args.env_overrides else None,
    )

    # ── 步骤 2: --list-plans 快速退出路径（不需要报告子目录） ──
    if args.list_plans:
        # 初始化日志（仅控制台，不需要子目录）
        reports_root = Path(args.report_dir)
        reports_root.mkdir(parents=True, exist_ok=True)
        log_file = str(reports_root / "list_plans.log")
        setup_logging("DEBUG", log_file)

        if args.list_json:
            output = list_plans(data, as_json=True)
            print(json.dumps(output, indent=2, ensure_ascii=False))
        else:
            print(list_plans(data))
        return

    # ── 步骤 3: 构建报告输出子目录 ──
    # 结构: {report_dir}/{plan_name}/{yyyy-MM-dd_HH-mm-ss}/
    plan_name = data["plan_name"]
    plan_name_safe = plan_name.replace("/", "_").replace("\\", "_").replace(" ", "_")
    timestamp = datetime.now().strftime("%Y-%m-%d_%H-%M-%S")

    reports_root = Path(args.report_dir)
    report_subdir = reports_root / plan_name_safe / timestamp
    report_subdir.mkdir(parents=True, exist_ok=True)

    # ── 步骤 4: 初始化日志系统（日志文件写入子目录） ──
    log_file = str(report_subdir / "test.log")
    log_level = args.log_level
    setup_logging(log_level, log_file)

    # ── 步骤 5: 处理环境覆盖 JSON ──
    env_overrides = None
    if args.env_overrides:
        env_overrides = json.loads(args.env_overrides)

    # ── 步骤 6: 初始化账号池 ──
    pool = AccountPool(args.accounts)

    # ── 步骤 7: 打印启动信息 ──
    globals_dict = data["globals"]
    logger.info("=" * 60)
    logger.info("API Test Framework — %s", plan_name)
    logger.info("Plan: %s | Accounts: %s | Rounds: %d | Concurrency: %d | Total users: %d",
                args.plan, args.accounts, args.rounds, args.concurrency,
                args.rounds * args.concurrency)
    logger.info("Threshold: %.1f%% | Ramp-up: %.1fs", args.success_threshold, args.ramp_up)
    logger.info("Report dir: %s", report_subdir)
    if args.env_pairs:
        logger.info("Env overrides: %s", args.env_pairs)
    logger.info("=" * 60)

    # ── 步骤 8: 创建批次调度器并执行 ──
    executor = BatchExecutor(
        pool=pool,
        config=data,
        rounds=args.rounds,
        concurrency=args.concurrency,
        ramp_up=args.ramp_up,
        success_threshold=args.success_threshold,
        log_level=args.log_level,
    )

    # 记录开始时间（用于报告）
    start_time = datetime.now()
    # 执行全部批次（阻塞直到完成或被中断）
    results, interrupted = await executor.run()
    # 记录结束时间
    end_time = datetime.now()

    # ── 步骤 9: 生成报告（全部写入 report_subdir） ──
    json_path = report_subdir / "report.json"
    html_path = report_subdir / "report.html"

    # 记录完整启动命令（供报告使用）
    command_line = " ".join(sys.argv)

    # 构建账号池统计信息
    pool_stats = {
        "total": pool.total_count,
        "batches": executor.get_batches_count(),
        "discarded_accounts": [],
    }

    # 调用 reporter 生成报告数据结构
    report_data = generate_report(
        results=executor.get_results(),
        plan_name=plan_name,
        plan_file=args.plan,
        start_time=start_time,
        end_time=end_time,
        interrupted=interrupted,
        command=command_line,
        framework_version="1.0.0",
        pool_stats=pool_stats,
        threshold=args.success_threshold,
        total_batches=executor.get_batches_count(),
        env_info=None,
    )

    # 写入 JSON 报告（先写，保证即使 HTML 渲染失败也有 JSON 可用）
    write_json_report(report_data, json_path)

    # 渲染 HTML 报告（Jinja2 模板 + 敏感字段脱敏）
    sensitive_fields = globals_dict.get("sensitive_fields")
    template_dir = Path(__file__).parent / "templates"
    render_html_report(report_data, template_dir, html_path, sensitive_fields)

    logger.info("Reports saved to: %s", report_subdir)

    # ── 步骤 10: 判断退出码 ──
    # 提前终止（Ctrl+C）视为失败
    passed = executor.is_passed()
    if interrupted:
        logger.warning("Test was interrupted")
        sys.exit(1)

    if passed:
        # 通过：成功率 ≥ 阈值
        logger.info("[PASS] ALL TESTS PASSED (%.1f%% >= %.1f%%)",
                     report_data["summary"]["pass_rate"], args.success_threshold)
        sys.exit(0)
    else:
        # 失败：成功率 < 阈值
        logger.error("[FAIL] TESTS FAILED (%.1f%% < %.1f%%)",
                      report_data["summary"]["pass_rate"], args.success_threshold)
        sys.exit(1)


# ── 程序入口 ──
if __name__ == "__main__":
    try:
        # 使用 asyncio.run 启动异步主函数
        asyncio.run(main())
    except KeyboardInterrupt:
        # 用户按 Ctrl+C 中断
        logger.info("Interrupted by user")
        sys.exit(1)
