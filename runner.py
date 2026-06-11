"""API 自动化测试框架 — 命令行入口"""

import argparse
import asyncio
import json
import logging
import sys
import time
from datetime import datetime
from pathlib import Path

from config_loader import load_config, list_plans
from account_pool import AccountPool
from executor import BatchExecutor
from reporter import generate_report, write_json_report
from html_reporter import render_html_report
from logger import setup_logging

logger = logging.getLogger("runner")


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="API Automation Test Framework",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("--plan", default="./plan.yaml", help="Test plan YAML file")
    parser.add_argument("--plan-name", default=None, help="Named plan within test_plans")
    parser.add_argument("--list-plans", action="store_true", help="List available plans and exit")
    parser.add_argument("--accounts", default="./accounts.csv", help="Account CSV file")
    parser.add_argument("--rounds", type=int, default=1, help="Total execution rounds")
    parser.add_argument("--concurrency", type=int, default=1, help="Users per batch")
    parser.add_argument("--report-dir", default="./reports", help="Report output directory")
    parser.add_argument("--success-threshold", type=float, default=95.0, help="Success rate threshold (0-100)")
    parser.add_argument("--log-level", default="INFO", choices=["DEBUG", "INFO", "WARNING"], help="Log level")
    parser.add_argument("--ramp-up", type=float, default=0, help="Ramp-up interval (seconds)")
    parser.add_argument("--env", action="append", dest="env_pairs", default=[], help="Override globals (key=value)")
    parser.add_argument("--env-overrides", default=None, help="JSON env overrides")

    # --list-plans --json support
    known, _ = parser.parse_known_args()
    if known.list_plans:
        # Just parse the plan related args
        pass
    return parser.parse_args()


async def main():
    args = parse_args()

    # Setup logging first
    report_dir = Path(args.report_dir)
    report_dir.mkdir(parents=True, exist_ok=True)
    log_file = str(report_dir / "test.log")
    log_level = "DEBUG" if args.list_plans else args.log_level
    setup_logging(log_level, log_file)

    # Load config
    env_overrides = None
    if args.env_overrides:
        env_overrides = json.loads(args.env_overrides)

    data = load_config(
        plan_path=args.plan,
        plan_name=args.plan_name if not args.list_plans else None,
        env_kv_pairs=args.env_pairs if args.env_pairs else None,
        env_overrides_json=env_overrides,
    )

    # --list-plans
    if args.list_plans:
        if "--json" in sys.argv:
            output = list_plans(data, as_json=True)
            print(json.dumps(output, indent=2, ensure_ascii=False))
        else:
            print(list_plans(data))
        return

    # Validate account pool size
    pool = AccountPool(args.accounts)

    # Startup message
    globals_dict = data["globals"]
    plan_name = data["plan_name"]
    logger.info("=" * 60)
    logger.info("API Test Framework — %s", plan_name)
    logger.info("Plan: %s | Accounts: %s | Rounds: %d | Concurrency: %d",
                 args.plan, args.accounts, args.rounds, args.concurrency)
    logger.info("Threshold: %.1f%% | Ramp-up: %.1fs", args.success_threshold, args.ramp_up)
    if args.env_pairs:
        logger.info("Env overrides: %s", args.env_pairs)
    logger.info("=" * 60)

    # Execute
    executor = BatchExecutor(
        pool=pool,
        config=data,
        rounds=args.rounds,
        concurrency=args.concurrency,
        ramp_up=args.ramp_up,
        success_threshold=args.success_threshold,
        log_level=args.log_level,
    )

    start_time = datetime.now()
    results, interrupted = await executor.run()
    end_time = datetime.now()

    # Generate reports
    timestamp = end_time.strftime("%Y-%m-%d_%H-%M-%S")
    plan_name_safe = plan_name.replace("/", "_").replace("\\", "_")
    report_prefix = f"report_{plan_name_safe}_{timestamp}"

    json_path = report_dir / f"{report_prefix}.json"
    html_path = report_dir / f"{report_prefix}.html"

    command_line = " ".join(sys.argv)

    pool_stats = {
        "total": pool.total_count,
        "batches": executor.get_batches_count(),
        "discarded_accounts": [],
    }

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

    write_json_report(report_data, json_path)

    # HTML report
    sensitive_fields = globals_dict.get("sensitive_fields")
    template_dir = Path(__file__).parent / "templates"
    render_html_report(report_data, template_dir, html_path, sensitive_fields)

    # Exit code
    passed = executor.is_passed()
    if interrupted:
        logger.warning("Test was interrupted")
        sys.exit(1)

    if passed:
        logger.info("✅ ALL TESTS PASSED (%.1f%% ≥ %.1f%%)",
                     report_data["summary"]["pass_rate"], args.success_threshold)
        sys.exit(0)
    else:
        logger.error("❌ TESTS FAILED (%.1f%% < %.1f%%)",
                      report_data["summary"]["pass_rate"], args.success_threshold)
        sys.exit(1)


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        logger.info("Interrupted by user")
        sys.exit(1)
