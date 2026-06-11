"""账号池管理器 — 全生命周期管理（asyncio.Lock 线程安全）

本模块负责：
1. 从 CSV 文件加载账号数据（username, password, 自定义列）
2. 维护账号四态状态机（idle → allocated → active → discarded）
3. 使用 asyncio.Lock 保证并发安全（acquire/recycle/discard 互斥）
4. 批次结束时统一回收所有 active 账号（清空 session，放回池中）

状态转换:
    idle ── acquire() ──▶ allocated ── mark_logged_in() ──▶ active
    active ── recycle_all_active() ──▶ idle  (批次结束，清 session)
    allocated ── login_retry 耗尽 ──▶ discarded  (永久移除)
"""

import csv
import asyncio
import logging
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from exceptions import ConfigError

logger = logging.getLogger(__name__)


@dataclass
class Account:
    """单个账号的数据结构

    不可变字段（来自 CSV）:
        username: 用户名（账号唯一标识）
        password: 密码
        extra: 自定义列键值对（CSV 中除 username/password 外的所有列）

    可变字段:
        state: 当前状态（idle | allocated | active | discarded）
        session: 登录后的会话数据（token、Cookie、提取变量），回收时清空
        discard_reason: 丢弃原因（仅 discarded 状态有效）
    """
    username: str
    password: str
    extra: dict[str, str] = field(default_factory=dict)
    state: str = "idle"           # idle → allocated → active → (idle | discarded)
    session: dict | None = None   # 登录后注入，回收时清空
    discard_reason: str = ""      # 丢弃原因记录


class AccountPool:
    """账号池管理器

    生命周期：
        CSV 加载 → idle → acquire() 取出 → allocated
        → mark_logged_in() 注入 session → active
        → 用户执行测试计划（session 保持）
        → 批次结束 → recycle_all_active() 清 session → idle 回池

    并发安全:
        所有状态变更操作均通过 asyncio.Lock 保护，
        确保同一账号不会被多个虚拟用户同时分配。
    """

    def __init__(self, accounts_file: str | Path):
        """初始化账号池

        参数:
            accounts_file: CSV 账号文件路径
                必需列: username, password
                自定义列: 自动注入用户变量池（如 email, role 等）

        异常:
            ConfigError: 文件不存在、无 username/password 列、无有效账号
        """
        self._lock = asyncio.Lock()           # 异步锁，保证线程安全
        self._accounts: list[Account] = []    # 所有账号（含各种状态）
        self._discarded: list[Account] = []   # 已丢弃账号列表（仅记录）
        self._load_csv(accounts_file)         # 加载 CSV 文件

    # ══════════════════════════════════════════════════════════════════════════
    # CSV 加载
    # ══════════════════════════════════════════════════════════════════════════

    def _load_csv(self, path: str | Path) -> None:
        """从 CSV 文件加载账号到池中

        流程:
            1. 打开 CSV 文件（utf-8-sig 编码，兼容 BOM）
            2. 读取列名（转为小写）
            3. 验证必需的 username, password 列存在
            4. 识别自定义列（非 username/password 的列作为 extra）
            5. 逐行创建 Account 对象并加入池中
        """
        filepath = Path(path)
        if not filepath.exists():
            raise ConfigError(f"Accounts file not found: {filepath}")

        with open(filepath, "r", encoding="utf-8-sig") as f:
            reader = csv.DictReader(f)
            if not reader.fieldnames:
                raise ConfigError(f"Empty or invalid CSV: {filepath}")

            # 列名统一为小写，便于匹配
            fieldnames = [fn.strip().lower() for fn in reader.fieldnames]

            if "username" not in fieldnames or "password" not in fieldnames:
                raise ConfigError(
                    f"CSV must contain 'username' and 'password' columns, got: {fieldnames}"
                )

            # 自定义列（除 username, password 外的所有列自动注入用户变量池）
            extra_columns = [c for c in fieldnames if c not in ("username", "password")]

            for row in reader:
                username = row.get("username", "").strip()
                password = row.get("password", "").strip()
                if not username:
                    continue  # 跳过空行

                # 提取自定义列值
                extra = {c: row.get(c, "").strip() for c in extra_columns}
                self._accounts.append(
                    Account(username=username, password=password, extra=extra)
                )

        if not self._accounts:
            raise ConfigError(f"No valid accounts found in {filepath}")

        logger.info("Loaded %d accounts from %s (custom columns: %s)",
                     len(self._accounts), filepath, extra_columns or "none")

    # ══════════════════════════════════════════════════════════════════════════
    # 只读属性
    # ══════════════════════════════════════════════════════════════════════════

    @property
    def available_count(self) -> int:
        """当前 idle 状态的可分配账号数"""
        return sum(1 for a in self._accounts if a.state == "idle")

    @property
    def total_count(self) -> int:
        """CSV 加载的账号总数（不含已丢弃）"""
        return len(self._accounts)

    @property
    def discarded_count(self) -> int:
        """已丢弃的账号总数"""
        return len(self._discarded)

    def get_user_variables(self, account: Account) -> dict:
        """将账号信息转为用户变量池

        返回:
            {
                "username": "alice@example.com",
                "password": "pass123",
                ...extra 自定义列...
            }

        这些变量会自动注入到用户执行上下文中。
        """
        vars_dict: dict[str, Any] = {
            "username": account.username,
            "password": account.password,
        }
        vars_dict.update(account.extra)
        return vars_dict

    # ══════════════════════════════════════════════════════════════════════════
    # 状态操作（全部通过 asyncio.Lock 保护）
    # ══════════════════════════════════════════════════════════════════════════

    async def acquire(self, n: int) -> list[Account]:
        """从池中取出最多 N 个 idle 账号，state → allocated

        参数:
            n: 请求的账号数量

        返回:
            实际取出的账号列表（可能少于 n，取决于池中可用数）

        线程安全:
            通过 asyncio.Lock 保证并发安全
        """
        async with self._lock:
            # 收集所有 idle 状态的账号
            idle_accounts = [a for a in self._accounts if a.state == "idle"]
            # 取前 n 个（或全部，如果不足 n）
            taken = idle_accounts[:n]
            # 标记为 allocated
            for a in taken:
                a.state = "allocated"
            logger.debug("Acquired %d/%d accounts (pool: %d idle)",
                         len(taken), n, self.available_count)
            return taken

    async def mark_logged_in(self, account: Account, session: dict) -> None:
        """标记账号登录成功，注入 session 数据，state → active

        参数:
            account: 已分配的账号
            session: 登录后提取的会话数据（token、Cookie、userId 等）
        """
        async with self._lock:
            account.session = session
            account.state = "active"
            logger.debug("Account '%s' logged in (active)", account.username)

    async def recycle(self, account: Account) -> None:
        """回收单个账号：清空 session → state → idle

        回收后该账号可被后续批次重新分配使用。
        """
        async with self._lock:
            account.session = None  # 清空 token/Cookie/提取变量
            account.state = "idle"

    async def recycle_all_active(self) -> int:
        """批次结束时批量回收所有 active 状态账号

        执行流程:
            1. 查找所有 state == "active" 的账号
            2. 逐个清空 session（token/Cookie/提取变量全部归零）
            3. 状态改为 idle
            4. 这些账号下一批次会重新登录获取全新 session

        返回:
            回收的账号数量
        """
        async with self._lock:
            active = [a for a in self._accounts if a.state == "active"]
            for a in active:
                a.session = None   # 清空会话数据，不跨批次混用
                a.state = "idle"   # 放回池中
            logger.info("Recycled %d active accounts → idle", len(active))
            return len(active)

    async def discard(self, account: Account, reason: str) -> None:
        """永久丢弃账号（登录失败，不可恢复）

        参数:
            account: 要丢弃的账号
            reason: 丢弃原因（如 "login_retry exhausted"）
        """
        async with self._lock:
            account.session = None
            account.state = "discarded"
            account.discard_reason = reason
            self._discarded.append(account)
            logger.warning("Account '%s' discarded: %s", account.username, reason)
