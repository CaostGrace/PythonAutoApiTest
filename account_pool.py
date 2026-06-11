"""账号池管理器 — 全生命周期管理（asyncio.Lock 线程安全）"""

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
    """账号数据结构"""
    username: str
    password: str
    extra: dict[str, str] = field(default_factory=dict)
    state: str = "idle"          # idle | allocated | active | discarded
    session: dict | None = None  # 登录后的 token/cookie/变量
    discard_reason: str = ""


class AccountPool:
    """账号池管理器

    生命周期：
        CSV 加载 → idle → acquire() → allocated → mark_logged_in() → active
        批次结束 → recycle_all_active() → idle (清 session)
    """

    def __init__(self, accounts_file: str | Path):
        self._lock = asyncio.Lock()
        self._accounts: list[Account] = []
        self._discarded: list[Account] = []
        self._load_csv(accounts_file)

    # ─── CSV 加载 ──────────────────────────────────────────────────────────────

    def _load_csv(self, path: str | Path) -> None:
        filepath = Path(path)
        if not filepath.exists():
            raise ConfigError(f"Accounts file not found: {filepath}")

        with open(filepath, "r", encoding="utf-8-sig") as f:
            reader = csv.DictReader(f)
            if not reader.fieldnames:
                raise ConfigError(f"Empty or invalid CSV: {filepath}")
            fieldnames = [fn.strip().lower() for fn in reader.fieldnames]

            if "username" not in fieldnames or "password" not in fieldnames:
                raise ConfigError(
                    f"CSV must contain 'username' and 'password' columns, got: {fieldnames}"
                )

            # 找出自定义列（非 username/password）
            extra_columns = [c for c in fieldnames if c not in ("username", "password")]

            for row in reader:
                username = row.get("username", "").strip()
                password = row.get("password", "").strip()
                if not username:
                    continue

                extra = {c: row.get(c, "").strip() for c in extra_columns}
                self._accounts.append(Account(username=username, password=password, extra=extra))

        if not self._accounts:
            raise ConfigError(f"No valid accounts found in {filepath}")
        logger.info("Loaded %d accounts from %s (custom columns: %s)",
                     len(self._accounts), filepath, extra_columns or "none")

    # ─── 属性 ──────────────────────────────────────────────────────────────────

    @property
    def available_count(self) -> int:
        return sum(1 for a in self._accounts if a.state == "idle")

    @property
    def total_count(self) -> int:
        return len(self._accounts)

    @property
    def discarded_count(self) -> int:
        return len(self._discarded)

    def get_user_variables(self, account: Account) -> dict:
        """将账号信息转为用户变量池"""
        vars_dict: dict[str, Any] = {
            "username": account.username,
            "password": account.password,
        }
        vars_dict.update(account.extra)
        return vars_dict

    # ─── 状态操作 ──────────────────────────────────────────────────────────────

    async def acquire(self, n: int) -> list[Account]:
        """取出最多 N 个 idle 账号"""
        async with self._lock:
            idle_accounts = [a for a in self._accounts if a.state == "idle"]
            taken = idle_accounts[:n]
            for a in taken:
                a.state = "allocated"
            logger.debug("Acquired %d/%d accounts (pool: %d idle)",
                         len(taken), n, self.available_count)
            return taken

    async def mark_logged_in(self, account: Account, session: dict) -> None:
        """标记登录成功，注入 session 数据"""
        async with self._lock:
            account.session = session
            account.state = "active"
            logger.debug("Account '%s' logged in (active)", account.username)

    async def recycle(self, account: Account) -> None:
        """回收单个账号：清 session → idle"""
        async with self._lock:
            account.session = None
            account.state = "idle"

    async def recycle_all_active(self) -> int:
        """批次结束时批量回收所有 active 账号"""
        async with self._lock:
            active = [a for a in self._accounts if a.state == "active"]
            for a in active:
                a.session = None
                a.state = "idle"
            logger.info("Recycled %d active accounts → idle", len(active))
            return len(active)

    async def discard(self, account: Account, reason: str) -> None:
        """永久丢弃账号"""
        async with self._lock:
            account.session = None
            account.state = "discarded"
            account.discard_reason = reason
            self._discarded.append(account)
            logger.warning("Account '%s' discarded: %s", account.username, reason)
