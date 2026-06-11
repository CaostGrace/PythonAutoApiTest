"""单用户执行器 — 步骤顺序执行、重试、自动重登"""

import asyncio
import time
import logging
from typing import Any
from dataclasses import dataclass, field

from account_pool import Account, AccountPool
from http_client import AsyncHTTPClient, HTTPResponse
from variable_resolver import VariableContext, resolve_variables, reset_sequences
from extractor import extract_from_response
from assertor import run_assertions, AssertionResult
from exceptions import StepFailureError, AuthFailureError, TimeoutError

logger = logging.getLogger(__name__)


@dataclass
class StepResult:
    """单次步骤执行结果（一次 repeat）"""
    step_id: str
    interface: str
    method: str
    url: str
    request_headers: dict = field(default_factory=dict)
    request_body: str = ""
    response_status: int = 0
    response_headers: dict = field(default_factory=dict)
    response_body: str = ""
    response_ms: float = 0
    assertions: list[AssertionResult] = field(default_factory=list)
    extracted: dict = field(default_factory=dict)
    retries: list[dict] = field(default_factory=list)
    auto_relogin: dict | None = None
    success: bool = False
    is_first_attempt: bool = True  # 是否为首次调用（用于 P99 统计）


@dataclass
class UserResult:
    """单个虚拟用户的完整执行结果"""
    username: str
    batch: int
    login_status: str = "not_attempted"
    steps: list[StepResult] = field(default_factory=list)
    total_steps: int = 0
    success_steps: int = 0
    failed_steps: int = 0
    duration_sec: float = 0
    status: str = "pending"  # pending | pass | failed | timeout


class UserRunner:
    """单用户执行器"""

    def __init__(
        self,
        account: Account,
        pool: AccountPool,
        config: dict,
        batch_num: int,
    ):
        self.account = account
        self.pool = pool
        self.config = config
        self.batch_num = batch_num
        self.globals = config["globals"]
        self.interfaces = config["interfaces"]
        self.custom_assertions = config.get("custom_assertions", [])
        self.steps = config["steps"]
        self.plan_name = config["plan_name"]

        # 接口查找表
        self._interface_map: dict[str, dict] = {
            iface["name"]: iface for iface in self.interfaces
        }

        # 用户变量池
        self.user_variables: dict[str, Any] = {
            "username": account.username,
            "password": account.password,
        }
        self.user_variables.update(account.extra)
        self.user_variables.update(self.globals)
        self.user_variables.setdefault("cookie_auto_inject", False)
        self.user_variables.setdefault("verbose_request_log", False)

        # is_login 提取提升
        self.user_variables.update(account.session or {})

        # 步骤级变量存储
        self.step_variables: dict[str, dict] = {}
        # 首调用计时（用于 P99 统计）
        self.first_attempt_times: list[float] = []

    async def run(self) -> UserResult:
        """执行该用户的完整测试计划"""
        started = time.monotonic()
        result = UserResult(username=self.account.username, batch=self.batch_num)

        async with AsyncHTTPClient(self.globals) as http:
            done = False
            for step in self.steps:
                if done:
                    break  # failure_handling stop 已触发

                step_id = step.get("id", "?")
                interface_name = step.get("interface", "")
                iface = self._interface_map.get(interface_name, {})

                # 确定步骤断言
                step_asserts = step.get("asserts")
                step_asserts_append = step.get("asserts_append")

                repeat_count = step.get("repeat", 1)
                delay = step.get("delay_between_repeats", 0)
                retry_count = step.get("retry", 0)
                retry_delay = step.get("retry_delay", 1)
                retry_on_auth = step.get("retry_on_auth_failure", False)
                failure_handling = step.get("failure_handling", "stop")

                for rep in range(repeat_count):
                    step_result = await self._execute_single_step(
                        http=http,
                        step=step,
                        iface=iface,
                        step_id=step_id,
                        retry_count=retry_count,
                        retry_delay=retry_delay,
                        retry_on_auth=retry_on_auth,
                        step_asserts=step_asserts,
                        step_asserts_append=step_asserts_append,
                        repeat_index=rep,
                    )
                    result.steps.append(step_result)

                    if step_result.success:
                        result.success_steps += 1
                    else:
                        result.failed_steps += 1
                        if failure_handling == "stop":
                            logger.warning("[%s] Step '%s' failed, stopping user", self.account.username, step_id)
                            done = True
                            break

                    if delay > 0 and (rep < repeat_count - 1 or not done):
                        await asyncio.sleep(delay)

        result.total_steps = len(self.steps)
        result.duration_sec = time.monotonic() - started
        result.status = "pass" if result.failed_steps == 0 else "failed"

        logger.info("[%s] Plan complete: %d/%d steps passed (%.1fs)",
                     self.account.username, result.success_steps, result.total_steps, result.duration_sec)

        return result

    async def _execute_single_step(
        self,
        http: AsyncHTTPClient,
        step: dict,
        iface: dict,
        step_id: str,
        retry_count: int,
        retry_delay: float,
        retry_on_auth: bool,
        step_asserts: list | None,
        step_asserts_append: list | None,
        repeat_index: int = 0,
    ) -> StepResult:
        """执行单次步骤（含重试）"""
        is_first = True
        retry_records: list[dict] = []
        auto_relogin_record: dict | None = None

        # 重试循环（首次 + retry 次）
        total_attempts = 1 + retry_count
        for attempt in range(total_attempts):
            try:
                # 变量解析
                resolved_params, _ = resolve_variables(
                    step.get("params", {}),
                    VariableContext(
                        step_params=step.get("params", {}),
                        user_variables=self.user_variables,
                        step_variables=self.step_variables,
                    ),
                )

                resolved_headers, _ = resolve_variables(
                    step.get("headers", {}),
                    VariableContext(
                        user_variables=self.user_variables,
                        step_variables=self.step_variables,
                    ),
                )

                resolved_body, _ = resolve_variables(
                    step.get("body", {}),
                    VariableContext(
                        user_variables=self.user_variables,
                        step_variables=self.step_variables,
                    ),
                )

                # 合并 headers
                final_headers = dict(iface.get("headers", {}))
                final_headers = _deep_merge(final_headers, resolved_headers)

                # 合并 body
                final_body = dict(iface.get("body", {})) if isinstance(iface.get("body"), dict) else iface.get("body")
                if isinstance(final_body, dict) and isinstance(resolved_body, dict):
                    final_body = _deep_merge(final_body, resolved_body)
                elif resolved_body:
                    final_body = resolved_body

                # 构建 URL
                url_context = VariableContext(user_variables=self.user_variables, step_variables=self.step_variables)
                raw_url = iface.get("url", "")
                resolved_url, _ = resolve_variables(raw_url, url_context)
                if isinstance(resolved_url, str):
                    final_url = resolved_url
                else:
                    final_url = str(resolved_url)

                method = iface.get("method", "GET").upper()

                # Auto-inject cookies
                if self.user_variables.get("cookie_auto_inject"):
                    for step_name, svars in self.step_variables.items():
                        for vname, vval in svars.items():
                            if isinstance(vval, str) and len(vval) < 500:
                                http.set_cookie(vname, vval)

                # 发送请求
                response = await http.request(
                    method=method,
                    url=final_url,
                    headers=final_headers,
                    body=final_body,
                    interface=iface,
                )

                # 401 自动重登
                if response.is_auth_failure and retry_on_auth and attempt == (total_attempts - 1):
                    try:
                        logger.info("[%s] 401 detected, attempting auto re-login", self.account.username)
                        relogin_result = await self._re_login(http)
                        auto_relogin_record = {"time": time.time(), "result": "success" if relogin_result else "failed"}
                        if relogin_result:
                            response = await http.request(
                                method=method, url=final_url, headers=final_headers,
                                body=final_body, interface=iface,
                            )
                    except Exception as e:
                        auto_relogin_record = {"time": time.time(), "result": f"failed: {e}"}

                # 提取变量
                extract_rules = iface.get("extract", [])
                extracted = extract_from_response(response, extract_rules)

                if iface.get("is_login"):
                    self.user_variables.update(extracted)
                    for k, v in extracted.items():
                        if v is not None:
                            self.user_variables[k] = v

                self.step_variables[step_id] = dict(extracted)

                # 运行断言
                all_pass, assertion_results = run_assertions(
                    response,
                    iface.get("asserts", []),
                    self.custom_assertions,
                    step_asserts,
                    step_asserts_append,
                )

                return StepResult(
                    step_id=step_id,
                    interface=iface.get("name", ""),
                    method=method,
                    url=final_url,
                    request_headers=final_headers,
                    request_body=str(final_body),
                    response_status=response.status_code,
                    response_headers=response.headers,
                    response_body=response.text[:2000],
                    response_ms=response.elapsed_ms,
                    assertions=assertion_results,
                    extracted=extracted,
                    retries=retry_records,
                    auto_relogin=auto_relogin_record,
                    success=all_pass,
                    is_first_attempt=is_first,
                )

            except asyncio.TimeoutError:
                retry_records.append({
                    "attempt": attempt + 1, "time": time.time(),
                    "reason": "timeout", "result": "retry" if attempt < total_attempts - 1 else "failed",
                })
                if attempt < total_attempts - 1:
                    await asyncio.sleep(retry_delay)
            except Exception as e:
                retry_records.append({
                    "attempt": attempt + 1, "time": time.time(),
                    "reason": str(e), "result": "retry" if attempt < total_attempts - 1 else "failed",
                })
                logger.error("[%s] Step '%s' error: %s", self.account.username, step_id, e)
                if attempt < total_attempts - 1:
                    await asyncio.sleep(retry_delay)

            is_first = False

        # 全部重试耗尽
        return StepResult(
            step_id=step_id,
            interface=iface.get("name", ""),
            method=iface.get("method", "GET"),
            url=iface.get("url", ""),
            response_status=0,
            success=False,
            is_first_attempt=False,
            retries=retry_records,
            auto_relogin=auto_relogin_record,
        )

    async def _re_login(self, http: AsyncHTTPClient) -> bool:
        """自动重登：找到 is_login=true 的接口并重新调用"""
        login_iface = None
        for iface in self.interfaces:
            if iface.get("is_login"):
                login_iface = iface
                break
        if not login_iface:
            logger.error("[%s] No login interface found for auto re-login", self.account.username)
            return False

        try:
            response = await http.request(
                method=login_iface.get("method", "POST"),
                url=login_iface.get("url", ""),
                headers=login_iface.get("headers", {}),
                body=login_iface.get("body", {}),
                interface=login_iface,
            )
            if response.is_success:
                extract_rules = login_iface.get("extract", [])
                extracted = extract_from_response(response, extract_rules)
                self.user_variables.update(extracted)
                logger.info("[%s] Auto re-login successful", self.account.username)
                return True
        except Exception as e:
            logger.error("[%s] Auto re-login failed: %s", self.account.username, e)
        return False


def _deep_merge(base: dict, override: dict) -> dict:
    """深度合并：同名 key 以 override 为准"""
    result = dict(base)
    for key, value in override.items():
        if key in result and isinstance(result[key], dict) and isinstance(value, dict):
            result[key] = _deep_merge(result[key], value)
        else:
            result[key] = value
    return result
