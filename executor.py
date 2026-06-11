"""批次调度引擎 — 批次拆分、并发控制、优雅退出"""

import asyncio
import time
import signal
import logging
from typing import Any

from account_pool import AccountPool
from user_runner import UserRunner, UserResult

logger = logging.getLogger(__name__)


class BatchExecutor:
    """批次调度引擎"""

    def __init__(
        self,
        pool: AccountPool,
        config: dict,
        rounds: int,
        concurrency: int,
        ramp_up: float = 0,
        success_threshold: float = 95.0,
        log_level: str = "INFO",
    ):
        self.pool = pool
        self.config = config
        self.rounds = rounds
        self.concurrency = concurrency
        self.ramp_up = ramp_up
        self.success_threshold = success_threshold
        self.log_level = log_level

        self._interrupted = False
        self._shutdown_event = asyncio.Event()
        self._all_results: list[UserResult] = []
        self._batches_completed = 0

    async def run(self) -> tuple[list[UserResult], bool]:
        """执行全部批次

        Returns:
            (全部用户结果, 是否被中断)
        """
        self._register_signals()

        # 检查账号池
        if self.pool.available_count < self.rounds:
            logger.warning(
                "Account pool has %d accounts but %d rounds requested. "
                "Will execute %d rounds max.",
                self.pool.available_count, self.rounds, self.pool.available_count,
            )

        total_start = time.monotonic()
        remaining_rounds = self.rounds

        while remaining_rounds > 0 and not self._shutdown_event.is_set():
            batch_num = self._batches_completed + 1

            # 本批次人数
            batch_size = min(self.concurrency, self.pool.available_count, remaining_rounds)
            if batch_size == 0:
                if self.pool.available_count == 0:
                    logger.warning("Account pool exhausted, stopping. %d rounds skipped.", remaining_rounds)
                break

            # 取出账号
            accounts = await self.pool.acquire(batch_size)
            logger.info(
                "Batch %d starting: %d users, %d remaining rounds",
                batch_num, len(accounts), remaining_rounds,
            )

            # 启动虚拟用户并发执行
            tasks = []
            for i, account in enumerate(accounts):
                if self.ramp_up > 0 and i > 0:
                    await asyncio.sleep(self.ramp_up)

                runner = UserRunner(account, self.pool, self.config, batch_num)
                task = asyncio.create_task(self._run_with_timeout(runner))
                tasks.append(task)

            # 等待全部完成
            logger.info("Waiting for %d users in batch %d ...", len(tasks), batch_num)
            batch_results = await asyncio.gather(*tasks, return_exceptions=True)

            # 收集结果、回收账号
            login_success = 0
            login_failed = 0
            for i, result in enumerate(batch_results):
                if isinstance(result, UserResult):
                    self._all_results.append(result)
                    login_success += 1
                    await self.pool.recycle(accounts[i])
                else:
                    login_failed += 1
                    await self.pool.discard(accounts[i], f"Exception: {result}")

            self._batches_completed += 1
            remaining_rounds -= batch_size

            elapsed = time.monotonic() - total_start
            success_rate = self._calc_success_rate()
            logger.info(
                "Batch %d complete: %d success, %d failed (%.1f%% pass rate, %.1fs elapsed, %d remaining)",
                batch_num, login_success, login_failed, success_rate, elapsed, remaining_rounds,
            )

        interrupted = self._shutdown_event.is_set()
        total_elapsed = time.monotonic() - total_start
        final_rate = self._calc_success_rate()
        if interrupted:
            logger.info(
                "Execution INTERRUPTED: %d batches, %.1f%% pass rate (%.1fs)",
                self._batches_completed, final_rate, total_elapsed,
            )
        else:
            logger.info(
                "Execution complete: %d batches, %.1f%% pass rate (%.1fs)",
                self._batches_completed, final_rate, total_elapsed,
            )

        return self._all_results, interrupted

    async def _run_with_timeout(self, runner: UserRunner) -> UserResult:
        """带超时控制的单用户执行"""
        user_timeout = self.config["globals"].get("user_timeout", 300)
        try:
            return await asyncio.wait_for(runner.run(), timeout=user_timeout)
        except asyncio.TimeoutError:
            logger.warning("[%s] User timeout after %ss", runner.account.username, user_timeout)
            result = UserResult(username=runner.account.username, batch=runner.batch_num)
            result.status = "timeout"
            result.duration_sec = user_timeout
            return result

    def _calc_success_rate(self) -> float:
        if not self._all_results:
            return 0.0
        passed = sum(1 for r in self._all_results if r.status == "pass")
        return (passed / len(self._all_results)) * 100

    def is_passed(self) -> bool:
        """是否通过（成功率 ≥ 阈值）"""
        return self._calc_success_rate() >= self.success_threshold

    def get_results(self) -> list[UserResult]:
        return list(self._all_results)

    def get_batches_count(self) -> int:
        return self._batches_completed

    @property
    def interrupted(self) -> bool:
        return self._interrupted

    # ─── 信号处理 ──────────────────────────────────────────────────────────────

    def _register_signals(self) -> None:
        try:
            loop = asyncio.get_running_loop()
            loop.add_signal_handler(signal.SIGINT, self._handle_interrupt)
            loop.add_signal_handler(signal.SIGTERM, self._handle_interrupt)
        except NotImplementedError:
            # Windows 不支持 add_signal_handler
            pass

    def _handle_interrupt(self) -> None:
        logger.info("Interrupt signal received — waiting for current batch to complete ...")
        self._interrupted = True
        self._shutdown_event.set()
