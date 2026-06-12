"""单用户执行器 — 步骤顺序执行、重试、自动重登

本模块是框架的核心编排层，负责:
1. 按 test_plan 步骤列表顺序执行每个步骤
2. 每个步骤: 变量解析 → HTTP 请求 → 响应提取 → 断言验证
3. repeat 循环（每次 repeat 独立解析变量、独立 retry 额度）
4. retry 重试（固定延迟 retry_delay，完整重走 变量→HTTP→提取→断言）
5. 401 自动重登（用原账号密码重新登录，专用 1 次不计 retry）
6. failure_handling: stop（终止用户）/ continue（继续下一步）
7. 步骤 headers/body 深度合并（同名覆盖，不同保留）
8. is_login 提取变量自动提升到用户变量池

数据流:
    UserRunner.run() → loop over steps → _execute_single_step() → retry loop
    → resolve variables → http_client.request() → extract → assert
    → UserResult (with StepResult list)
"""

import asyncio
import time
import logging
from typing import Any
from dataclasses import dataclass, field

from account_pool import Account, AccountPool
from http_client import AsyncHTTPClient, HTTPResponse
from variable_resolver import VariableContext, resolve_variables
from extractor import extract_from_response
from assertor import run_assertions, AssertionResult

logger = logging.getLogger(__name__)


# ═══════════════════════════════════════════════════════════════════════════════
# 数据结构
# ═══════════════════════════════════════════════════════════════════════════════


@dataclass
class StepResult:
    """单次步骤执行结果（一次 repeat）"""
    step_id: str                                    # 步骤 ID（如 step_login）
    interface: str                                  # 接口名称（如 login）
    method: str                                     # HTTP 方法
    url: str                                        # 实际请求 URL（变量已替换）
    request_headers: dict = field(default_factory=dict)   # 实际发送的请求头
    request_body: str = ""                          # 实际发送的请求体（字符串形式）
    response_status: int = 0                        # HTTP 响应状态码
    response_headers: dict = field(default_factory=dict)  # 响应头
    response_body: str = ""                         # 响应体（前 2000 字符）
    response_ms: float = 0                          # 请求耗时毫秒
    assertions: list[AssertionResult] = field(default_factory=list)  # 断言结果列表
    extracted: dict = field(default_factory=dict)   # 提取的变量键值对
    retries: list[dict] = field(default_factory=list)    # 重试记录 [{attempt, time, reason, result}]
    auto_relogin: dict | None = None                # 是否触发自动重登 {time, result}
    success: bool = False                           # 本次调用是否成功
    is_first_attempt: bool = True                   # 是否为首次调用（用于 P99 统计排除重试）


@dataclass
class UserResult:
    """单个虚拟用户的完整执行结果"""
    username: str                                   # 账号用户名
    batch: int                                      # 所属批次序号
    login_status: str = "not_attempted"             # 登录状态
    steps: list[StepResult] = field(default_factory=list)  # 所有步骤结果
    total_steps: int = 0                            # 计划中的步骤总数
    success_steps: int = 0                          # 成功的步骤数
    failed_steps: int = 0                           # 失败的步骤数
    duration_sec: float = 0                         # 总耗时秒数
    status: str = "pending"                         # pending | pass | failed | timeout


# ═══════════════════════════════════════════════════════════════════════════════
# 用户执行器
# ═══════════════════════════════════════════════════════════════════════════════


class UserRunner:
    """单用户执行器

    每个虚拟用户对应一个 UserRunner 实例，负责按 test_plan 顺序执行全部步骤。
    持有独立的用户变量池（包含 CSV 注入 + globals 注入 + is_login 提升）。
    """

    def __init__(
        self,
        account: Account,
        pool: AccountPool,
        config: dict,
        batch_num: int,
    ):
        """初始化用户执行器

        参数:
            account: 分配的账号对象
            pool: 账号池（供登录成功后注入 session）
            config: load_config() 返出的完整配置
            batch_num: 所属批次序号
        """
        self.account = account
        self.pool = pool
        self.config = config
        self.batch_num = batch_num

        # 快捷引用
        self.globals = config["globals"]
        self.interfaces = config["interfaces"]
        self.custom_assertions = config.get("custom_assertions", [])
        self.steps = config["steps"]
        self.plan_name = config["plan_name"]

        # 加密方法注册表（用于 encrypt_fields / decrypt_response）
        from encryptor import EncryptorRegistry
        self.encrypt_registry = EncryptorRegistry(config.get("encrypt_methods", []))

        # 接口查找表: {interface_name: interface_dict}
        self._interface_map: dict[str, dict] = {
            iface["name"]: iface for iface in self.interfaces
        }

        # ══ 初始化用户变量池 ══
        # 优先级: step params > user_variables > step_extract
        self.user_variables: dict[str, Any] = {
            "username": account.username,
            "password": account.password,
        }
        self.user_variables.update(account.extra)      # CSV 自定义列
        self.user_variables.update(self.globals)        # globals 配置值

        # 默认值设置
        self.user_variables.setdefault("cookie_auto_inject", False)
        self.user_variables.setdefault("verbose_request_log", False)

        # HTML 解析器配置
        self.html_parser = self.globals.get("html_parser", "html.parser")

        # is_login 提取变量提升（account.session 包含登录步骤提取的变量）
        self.user_variables.update(account.session or {})

        # 步骤级变量存储: {step_id: {var_name: value}}
        self.step_variables: dict[str, dict] = {}

        # 首次调用耗时（用于 P99 统计）
        self.first_attempt_times: list[float] = []

    def _resolve_base_url(self, step: dict, iface: dict) -> str | None:
        """解析 base_url 优先级: 步骤 > 接口 > globals.base_url > globals.base_urls.default

        返回:
            None（不覆盖）或有效的 base_url 字符串
        """
        # 步骤级 base_url
        if "base_url" in step and step["base_url"]:
            return step["base_url"]
        # 接口级 base_url
        if "base_url" in iface and iface["base_url"]:
            return iface["base_url"]
        # globals.base_url 已在 user_variables 中
        return None

    async def run(self) -> UserResult:
        """执行该用户的完整测试计划

        执行流程:
            1. 创建 AsyncHTTPClient（用户级 Cookie jar 隔离）
            2. 遍历 steps 列表，按顺序执行
            3. 若 failure_handling=stop 触发，立即终止后续步骤
            4. 收集所有 StepResult → 返回 UserResult

        返回:
            UserResult: 用户的完整执行结果
        """
        started = time.monotonic()
        result = UserResult(username=self.account.username, batch=self.batch_num)
        # 计算预期的总执行次数（每个步骤的 repeat 次数的总和）
        result.total_steps = sum(s.get("repeat", 1) for s in self.steps)

        # 使用 async with 上下文管理 HTTP 客户端生命周期
        async with AsyncHTTPClient(self.globals) as http:
            done = False  # 是否因 failure_handling=stop 中止

            for step in self.steps:
                if done:
                    break  # 前面某步骤 stop 触发了，跳过剩余步骤

                step_id = step.get("id", "?")
                interface_name = step.get("interface", "")

                # 查找对应的接口定义
                iface = self._interface_map.get(interface_name, {})

                # ══ 读取步骤配置 ══
                step_asserts = step.get("asserts")          # 步骤级覆盖断言
                step_asserts_append = step.get("asserts_append")  # 步骤级追加断言
                repeat_count = step.get("repeat", 1)        # 重复执行次数
                delay = step.get("delay_between_repeats", 0)  # 重复间隔秒
                retry_count = step.get("retry", 0)          # 重试次数
                retry_delay = step.get("retry_delay", 1)    # 重试间隔秒
                retry_on_auth = step.get("retry_on_auth_failure", False)  # 401 自动重登
                failure_handling = step.get("failure_handling", "stop")   # 失败行为

                # ══ repeat 循环: 每个 repeat 独立变量解析 + 独立 retry ══
                for rep in range(repeat_count):
                    # 执行单次步骤（含 retry 重试循环）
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
                        # failure_handling=stop → 立即终止该用户（不等同批次其他用户）
                        if failure_handling == "stop":
                            logger.warning(
                                "[%s] Step '%s' failed, stopping user",
                                self.account.username, step_id,
                            )
                            done = True
                            break  # 退出 repeat 循环

                    # repeat 间延迟等待
                    if delay > 0 and (rep < repeat_count - 1 or not done):
                        await asyncio.sleep(delay)

                # 更新登录状态：首个 is_login 步骤完成后标记成功/失败
                if iface.get("is_login") and result.login_status == "not_attempted":
                    result.login_status = "success" if result.steps and result.steps[-1].success else "failed"

        # ══ 汇总结果 ══
        result.duration_sec = time.monotonic() - started
        result.status = "pass" if result.failed_steps == 0 else "failed"

        logger.info("[%s] Plan complete: %d/%d steps passed (%.1fs)",
                     self.account.username, result.success_steps,
                     result.total_steps, result.duration_sec)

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
        """执行单次步骤（含 retry 重试循环）

        执行流程（每次尝试）:
            1. 解析变量（params/headers/body/url 中的占位符）
            2. 合并步骤 headers/body 到接口定义
            3. 发送 HTTP 请求
            4. 如返回 401 且允许重登 → 自动重新登录 → 重试请求
            5. 提取响应变量（extract）
            6. 执行断言（asserts）
            7. 成功返回，失败则等待 retry_delay 后重试

        参数:
            http: HTTP 客户端
            step: 步骤配置
            iface: 接口定义
            step_id: 步骤 ID
            retry_count: 重试次数（不含首次）
            retry_delay: 重试间隔秒
            retry_on_auth: 是否 401 自动重登
            step_asserts: 步骤覆盖断言
            step_asserts_append: 步骤追加断言
            repeat_index: repeat 序号（0-based）
        """
        is_first = True  # 是否为首次尝试（用于 P99 统计）
        retry_records: list[dict] = []  # 重试记录
        auto_relogin_record: dict | None = None  # 自动重登记录

        # 总尝试次数 = 首次 + retry 次数
        total_attempts = 1 + retry_count
        for attempt in range(total_attempts):
            try:
                # ══ 步骤 1: 变量解析（每次尝试都重新解析） ══
                # 先预解析 step params（如将 {{step_xxx.var}} 解析为实际值），
                # 再作为 VariableContext.step_params 注入（最高优先级覆盖同名变量）
                step_params_raw = step.get("params", {})
                resolved_step_params, _ = resolve_variables(
                    step_params_raw,
                    VariableContext(
                        user_variables=self.user_variables,
                        step_variables=self.step_variables,
                    ),
                )

                # 步骤级 headers 变量解析
                resolved_headers, _ = resolve_variables(
                    step.get("headers", {}),
                    VariableContext(
                        step_params=resolved_step_params,
                        user_variables=self.user_variables,
                        step_variables=self.step_variables,
                    ),
                )

                # 步骤级 body 变量解析
                resolved_body, _ = resolve_variables(
                    step.get("body", {}),
                    VariableContext(
                        step_params=resolved_step_params,
                        user_variables=self.user_variables,
                        step_variables=self.step_variables,
                    ),
                )

                # ══ 步骤 2: headers/body 深度合并 ══
                # headers: 接口定义为基础，步骤覆盖同名 key
                final_headers = dict(iface.get("headers", {}))
                final_headers = _deep_merge(final_headers, resolved_headers)

                # 解析合并后 headers 中的变量（如 Authorization: Bearer {{accessToken}}）
                if isinstance(final_headers, dict):
                    final_headers, _ = resolve_variables(
                        final_headers,
                        VariableContext(
                            step_params=resolved_step_params,
                            user_variables=self.user_variables,
                            step_variables=self.step_variables,
                        ),
                    )

                # body: 接口定义为基础，步骤覆盖同名 key
                final_body = dict(iface.get("body", {})) if isinstance(iface.get("body"), dict) else iface.get("body")
                if isinstance(final_body, dict) and isinstance(resolved_body, dict):
                    final_body = _deep_merge(final_body, resolved_body)
                elif resolved_body:
                    final_body = resolved_body

                # ══ base_url 解析优先级: 步骤 > 接口 > globals.base_url > base_urls.default ══
                resolved_base_url = self._resolve_base_url(step, iface)
                if resolved_base_url:
                    self.user_variables["base_url"] = resolved_base_url

                # ══ 解析合并后 body 中的变量（必须在 encrypt_fields 之前，确保加密的是明文值） ══
                if isinstance(final_body, dict):
                    final_body, _ = resolve_variables(
                        final_body,
                        VariableContext(
                            step_params=resolved_step_params,
                            user_variables=self.user_variables,
                            step_variables=self.step_variables,
                        ),
                    )

                # ══ 字段级请求加密（body 合并 + 变量解析之后、发送之前） ══
                step_encrypt_fields = step.get("encrypt_fields")      # 步骤级覆盖
                iface_encrypt_fields = iface.get("encrypt_fields", [])
                effective_encrypt_fields = step_encrypt_fields if step_encrypt_fields is not None else iface_encrypt_fields
                if effective_encrypt_fields and isinstance(final_body, dict):
                    from encryptor import encrypt_fields
                    final_body = encrypt_fields(final_body, effective_encrypt_fields, self.encrypt_registry)

                # ══ 请求整体加密配置 ══
                step_encrypt_body = step.get("encrypt_body")
                iface_encrypt_body = iface.get("encrypt_body")
                encrypt_body_cfg = step_encrypt_body if step_encrypt_body is not None else iface_encrypt_body
                encrypt_body_method = None
                if encrypt_body_cfg and encrypt_body_cfg.get("enabled"):
                    encrypt_body_method = self.encrypt_registry.get(encrypt_body_cfg["method"])

                # ══ 步骤 3: URL 变量解析 ══
                url_context = VariableContext(
                    step_params=resolved_step_params,
                    user_variables=self.user_variables,
                    step_variables=self.step_variables,
                )
                raw_url = iface.get("url", "")
                resolved_url, _ = resolve_variables(raw_url, url_context)
                final_url = str(resolved_url) if not isinstance(resolved_url, str) else resolved_url

                method = iface.get("method", "GET").upper()

                # ══ 响应解密配置 ══
                step_decrypt = step.get("decrypt_response")
                iface_decrypt = iface.get("decrypt_response")
                decrypt_cfg = step_decrypt if step_decrypt is not None else iface_decrypt
                decrypt_method = None
                if decrypt_cfg and decrypt_cfg.get("enabled") and not decrypt_cfg.get("fields"):
                    decrypt_method = self.encrypt_registry.get(decrypt_cfg["method"])

                # ══ 步骤 4: Cookie 自动注入（如果开启） ══
                if self.user_variables.get("cookie_auto_inject"):
                    for step_name, svars in self.step_variables.items():
                        for vname, vval in svars.items():
                            if isinstance(vval, str) and len(vval) < 500:
                                http.set_cookie(vname, vval)

                # ══ 步骤 5: 发送 HTTP 请求 ══
                response = await http.request(
                    method=method,
                    url=final_url,
                    headers=final_headers,
                    body=final_body,
                    interface=iface,
                    encrypt_body_method=encrypt_body_method,
                    decrypt_response_method=decrypt_method,
                )

                # ══ 字段级响应解密（整体解密后，按 decrypt_response.fields 解密指定字段） ══
                if decrypt_cfg and decrypt_cfg.get("fields") and response.is_success:
                    from encryptor import decrypt_fields
                    try:
                        resp_json = response.json()
                        decrypted_vars = decrypt_fields(resp_json, decrypt_cfg["fields"], self.encrypt_registry)
                        self.user_variables.update(decrypted_vars)
                        logger.debug("[%s] Response fields decrypted: %s", self.account.username, list(decrypted_vars.keys()))
                    except Exception as e:
                        logger.error("[%s] Response field decryption failed: %s", self.account.username, e)

                # ══ 步骤 6: 401 自动重登（仅当还有 retry 额度时的最后一次尝试） ══
                if response.is_auth_failure and retry_on_auth and attempt == (total_attempts - 1):
                    try:
                        logger.info("[%s] 401 detected, attempting auto re-login",
                                    self.account.username)
                        relogin_result = await self._re_login(http)
                        auto_relogin_record = {
                            "time": time.time(),
                            "result": "success" if relogin_result else "failed",
                        }
                        # 重登成功后，用新 token/headers 重新发送原请求（仅 1 次）
                        if relogin_result:
                            response = await http.request(
                                method=method, url=final_url,
                                headers=final_headers, body=final_body, interface=iface,
                                encrypt_body_method=encrypt_body_method,
                                decrypt_response_method=decrypt_method,
                            )
                    except Exception as e:
                        auto_relogin_record = {"time": time.time(), "result": f"failed: {e}"}

                # ══ 步骤 7: 从响应中提取变量 ══
                extract_rules = iface.get("extract", [])
                extracted = extract_from_response(response, extract_rules, self.html_parser)

                # is_login 接口提取的变量自动提升到用户变量池
                if iface.get("is_login"):
                    for k, v in extracted.items():
                        if v is not None:
                            self.user_variables[k] = v
                    # 通知账号池：登录成功，更新状态为 active
                    await self.pool.mark_logged_in(self.account, dict(extracted))

                # 存储到步骤级变量（供后续步骤通过 {{step_id.var}} 引用）
                self.step_variables[step_id] = dict(extracted)

                # ══ 步骤 8: 运行断言 ══
                all_pass, assertion_results = run_assertions(
                    response,
                    iface.get("asserts", []),        # 接口级断言
                    self.custom_assertions,           # 自定义断言注册表
                    step_asserts,                     # 步骤覆盖断言
                    step_asserts_append,              # 步骤追加断言
                )

                # ══ 成功返回 ══
                return StepResult(
                    step_id=step_id,
                    interface=iface.get("name", ""),
                    method=method,
                    url=final_url,
                    request_headers=final_headers,
                    request_body=str(final_body),
                    response_status=response.status_code,
                    response_headers=response.headers,
                    response_body=response.text[:2000],  # 报告只保留前 2000 字符
                    response_ms=response.elapsed_ms,
                    assertions=assertion_results,
                    extracted=extracted,
                    retries=retry_records,
                    auto_relogin=auto_relogin_record,
                    success=all_pass,
                    is_first_attempt=is_first,
                )

            except asyncio.TimeoutError:
                # 超时：记录重试信息
                retry_records.append({
                    "attempt": attempt + 1,
                    "time": time.time(),
                    "reason": "timeout",
                    "result": "retry" if attempt < total_attempts - 1 else "failed",
                })
                if attempt < total_attempts - 1:
                    await asyncio.sleep(retry_delay)
            except Exception as e:
                # 其他异常：记录并重试
                retry_records.append({
                    "attempt": attempt + 1,
                    "time": time.time(),
                    "reason": str(e),
                    "result": "retry" if attempt < total_attempts - 1 else "failed",
                })
                logger.error("[%s] Step '%s' error: %s", self.account.username, step_id, e)
                if attempt < total_attempts - 1:
                    await asyncio.sleep(retry_delay)

            is_first = False  # 后续尝试都标记为非首次

        # ══ 全部重试耗尽：标记失败 ══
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
        """执行自动重登: 找到 is_login=true 的接口并重新调用

        返回:
            True: 重登成功
            False: 重登失败
        """
        # 查找标记为 is_login 的接口定义
        login_iface = None
        for iface in self.interfaces:
            if iface.get("is_login"):
                login_iface = iface
                break

        if not login_iface:
            logger.error("[%s] No login interface found for auto re-login",
                         self.account.username)
            return False

        try:
            # 用原账号密码重新调用登录接口
            response = await http.request(
                method=login_iface.get("method", "POST"),
                url=login_iface.get("url", ""),
                headers=login_iface.get("headers", {}),
                body=login_iface.get("body", {}),
                interface=login_iface,
            )

            if response.is_success:
                # 提取新 token 等变量并更新用户变量池
                extract_rules = login_iface.get("extract", [])
                extracted = extract_from_response(response, extract_rules, self.html_parser)
                self.user_variables.update(extracted)
                logger.info("[%s] Auto re-login successful", self.account.username)
                return True
        except Exception as e:
            logger.error("[%s] Auto re-login failed: %s", self.account.username, e)

        return False


def _deep_merge(base: dict, override: dict) -> dict:
    """深度合并两个字典: 同名 key 以 override 为准，不同 key 保留

    用于步骤 headers/body 合并到接口定义的同名字段:
        - 同级同名 key → override 覆盖 base
        - 不同 key → 保留 base 的值
        - 嵌套 dict → 递归深度合并
        - 非 dict 值 → override 直接替换 base
    """
    result = dict(base)
    for key, value in override.items():
        if key in result and isinstance(result[key], dict) and isinstance(value, dict):
            result[key] = _deep_merge(result[key], value)
        else:
            result[key] = value
    return result
