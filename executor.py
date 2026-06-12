"""批次调度引擎 — 批次拆分、并发控制、优雅退出

本模块负责：
1. 将总轮次按 concurrency 拆分为多个串行批次
2. 每个批次内启动 N 个 asyncio 协程并行执行虚拟用户
3. 支持斜坡启动（ramp-up）—— 每启动一个用户后等待 N 秒
4. 优雅退出：收到 SIGINT/SIGTERM 信号后等待当前批次完成再退出
5. 批次结束后统一回收 account_pool 中的 active 账号

执行公式:
    total_users = rounds × concurrency
    每批次人数 = min(concurrency, pool.available_count, remaining_rounds)
"""

import asyncio
import time
import signal
import logging
from typing import Any

from account_pool import AccountPool
from user_runner import UserRunner, UserResult

logger = logging.getLogger(__name__)


class BatchExecutor:
    """批次调度引擎

    生命周期:
        1. 计算第一批次人数: N = min(concurrency, available, remaining)
        2. 从账号池 acquire(N) 取出账号
        3. 可选斜坡启动: await asyncio.sleep(ramp_up) 间隔启动
        4. asyncio.gather 启动 N 个 UserRunner 协程并行执行
        5. 等待全部完成 → 收集结果 → 回收账号
        6. 重复直到 rounds 完成或账号池耗尽
    """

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
        """初始化批次调度器

        参数:
            pool: 账号池管理器
            config: 经过 load_config() 校验的完整配置（含 globals, interfaces, steps 等）
            rounds: 总执行轮次数（每轮有 concurrency 个虚拟用户并发，总用户数 = rounds × concurrency）
            concurrency: 每批次最大并发用户数
            ramp_up: 斜坡启动间隔秒数（0=即时全部启动）
            success_threshold: 成功率阈值（0-100），用于最终 is_passed() 判断
            log_level: 日志级别
        """
        self.pool = pool
        self.config = config
        self.rounds = rounds
        self.concurrency = concurrency
        self.ramp_up = ramp_up
        self.success_threshold = success_threshold
        self.log_level = log_level

        # 中断标志（由信号处理器设置）
        self._interrupted = False
        # 关闭事件（asyncio.Event 用于通知信号到来）
        self._shutdown_event = asyncio.Event()
        # 所有批次的执行结果累积
        self._all_results: list[UserResult] = []
        # 已完成的批次数
        self._batches_completed = 0

    async def run(self) -> tuple[list[UserResult], bool]:
        """执行全部批次

        返回:
            (全部用户的执行结果列表, 是否被中断)
        """
        # 注册系统信号处理器（SIGINT=Ctrl+C, SIGTERM=终止信号）
        self._register_signals()

        # 总用户数 = 轮次 × 每轮并发数
        total_users = self.rounds * self.concurrency

        # 检查账号池是否足够
        if self.pool.available_count < total_users:
            logger.warning(
                "Account pool has %d accounts but %d total users requested "
                "(%d rounds × %d concurrency). Will execute at most %d users.",
                self.pool.available_count, total_users,
                self.rounds, self.concurrency,
                self.pool.available_count,
            )

        total_start = time.monotonic()     # 记录总开始时间
        remaining_rounds = total_users      # 剩余待执行用户数

        # ══ 批次循环 ══
        while remaining_rounds > 0 and not self._shutdown_event.is_set():
            batch_num = self._batches_completed + 1

            # 计算本批次人数: 取 concurrency、可用账号数、剩余用户数三者最小值
            batch_size = min(
                self.concurrency,
                self.pool.available_count,
                remaining_rounds,
            )
            if batch_size == 0:
                if self.pool.available_count == 0:
                    logger.warning(
                        "Account pool exhausted, stopping. %d users skipped.",
                        remaining_rounds,
                    )
                break

            # 步骤 1: 从账号池取出账号
            accounts = await self.pool.acquire(batch_size)
            logger.info(
                "Batch %d starting: %d users, %d remaining rounds",
                batch_num, len(accounts), remaining_rounds,
            )

            # 步骤 2: 创建 UserRunner 任务（支持斜坡启动）
            tasks = []
            for i, account in enumerate(accounts):
                # 斜坡启动：第一个用户立即启动，后续每启动一个等待 ramp_up 秒
                if self.ramp_up > 0 and i > 0:
                    await asyncio.sleep(self.ramp_up)

                # 为每个用户创建 UserRunner 并包装为 asyncio Task
                runner = UserRunner(account, self.pool, self.config, batch_num)
                # 用 _run_with_timeout 包装，支持 user_timeout 超时控制
                task = asyncio.create_task(self._run_with_timeout(runner))
                tasks.append(task)

            # 步骤 3: 等待全部用户执行完毕（并行）
            logger.info("Waiting for %d users in batch %d ...", len(tasks), batch_num)
            batch_results = await asyncio.gather(*tasks, return_exceptions=True)

            # 步骤 4: 收集结果并回收账号
            login_success = 0
            login_failed = 0
            for i, result in enumerate(batch_results):
                if isinstance(result, UserResult):
                    # 正常完成 → 回收账号
                    self._all_results.append(result)
                    login_success += 1
                    await self.pool.recycle(accounts[i])
                else:
                    # 异常 → 丢弃账号
                    login_failed += 1
                    await self.pool.discard(accounts[i], f"Exception: {result}")

            # 批次结束后统一清理所有 active 状态账号（清空 session，放回池中）
            recycled = await self.pool.recycle_all_active()
            if recycled:
                logger.debug("Recycled %d active accounts after batch %d", recycled, batch_num)

            # 更新计数
            self._batches_completed += 1
            remaining_rounds -= batch_size

            # 输出批次进度
            elapsed = time.monotonic() - total_start
            success_rate = self._calc_success_rate()
            logger.info(
                "Batch %d complete: %d success, %d failed "
                "(%.1f%% pass rate, %.1fs elapsed, %d remaining)",
                batch_num, login_success, login_failed,
                success_rate, elapsed, remaining_rounds,
            )

        # ══ 执行结束 ══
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
        """带超时控制的单用户执行

        通过 asyncio.wait_for 包装 UserRunner.run()，
        若超过 globals.user_timeout 秒则抛出 TimeoutError 并标记用户为 timeout。

        参数:
            runner: 已初始化的单用户执行器

        返回:
            UserResult: 执行结果（正常或超时）
        """
        user_timeout = self.config["globals"].get("user_timeout", 300)
        try:
            # 等待用户执行完成或超时
            return await asyncio.wait_for(runner.run(), timeout=user_timeout)
        except asyncio.TimeoutError:
            # 超时：标记用户失败
            logger.warning("[%s] User timeout after %ss",
                           runner.account.username, user_timeout)
            result = UserResult(
                username=runner.account.username,
                batch=runner.batch_num,
            )
            result.status = "timeout"
            result.duration_sec = user_timeout
            return result

    def _calc_success_rate(self) -> float:
        """计算当前成功率（仅用于批次间进度日志，最终结论用 is_passed）"""
        if not self._all_results:
            return 0.0
        passed = sum(1 for r in self._all_results if r.status == "pass")
        return (passed / len(self._all_results)) * 100

    def is_passed(self) -> bool:
        """判断测试是否通过（成功率 ≥ 阈值）"""
        return self._calc_success_rate() >= self.success_threshold

    def get_results(self) -> list[UserResult]:
        """获取所有用户的执行结果"""
        return list(self._all_results)

    def get_batches_count(self) -> int:
        """获取已完成的批次数"""
        return self._batches_completed

    @property
    def interrupted(self) -> bool:
        """是否被用户中断"""
        return self._interrupted

    # ══════════════════════════════════════════════════════════════════════════
    # 信号处理（优雅退出）
    # ══════════════════════════════════════════════════════════════════════════

    def _register_signals(self) -> None:
        """注册 SIGINT（Ctrl+C）和 SIGTERM 信号处理器

        收到信号后不立即退出，而是设置 shutdown_event，
        让当前批次自然完成后才退出。

        注意: Windows 上 asyncio 不支持 add_signal_handler，
        会捕获 NotImplementedError 并降级处理。
        """
        try:
            loop = asyncio.get_running_loop()
            loop.add_signal_handler(signal.SIGINT, self._handle_interrupt)
            loop.add_signal_handler(signal.SIGTERM, self._handle_interrupt)
        except NotImplementedError:
            # Windows 不支持 add_signal_handler，信号由 KeyboardInterrupt 处理
            pass

    def _handle_interrupt(self) -> None:
        """中断信号处理：设置标志，等待当前批次完成"""
        logger.info("Interrupt signal received — waiting for current batch to complete ...")
        self._interrupted = True
        self._shutdown_event.set()  # 通知批次循环停止
