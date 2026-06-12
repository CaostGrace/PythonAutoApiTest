"""异步 HTTP 客户端封装（基于 httpx）

本模块负责：
1. 封装 httpx.AsyncClient 提供统一的异步 HTTP 请求接口
2. 自动注入 User-Agent 和 X-Request-Id 请求头
3. SSL 证书验证策略（配置文件 > 环境变量 PYTHONHTTPSVERIFY）
4. 响应体大小截断（max_response_size，防止内存溢出）
5. 请求超时控制（接口级 > 全局级）
6. Cookie 手动注入（set_cookie）和自动注入（cookie_auto_inject）
7. 统一 HTTPResponse 对象（成功/超时/错误均返回同一类型）

每个虚拟用户持有独立的 AsyncHTTPClient 实例，拥有独立的 Cookie jar。
"""

import uuid
import logging
import os
from typing import Any

import httpx

logger = logging.getLogger(__name__)

# 默认 User-Agent（框架名 + 版本号）
_DEFAULT_USER_AGENT = "auto-test-framework/1.0"


# ═══════════════════════════════════════════════════════════════════════════════
# 配置解析辅助函数
# ═══════════════════════════════════════════════════════════════════════════════


def _should_verify_ssl(globals_dict: dict) -> bool:
    """确定 SSL 证书验证策略

    优先级: 配置文件 globals.verify_ssl > 环境变量 PYTHONHTTPSVERIFY

    返回:
        True: 验证 SSL 证书（生产环境推荐）
        False: 跳过 SSL 验证（DEV 环境自签名证书时使用）
    """
    if "verify_ssl" in globals_dict:
        return bool(globals_dict["verify_ssl"])
    env_val = os.environ.get("PYTHONHTTPSVERIFY", "1").lower()
    return env_val not in ("0", "false", "no", "off")


def _get_timeout(interface: dict | None, globals_dict: dict) -> float:
    """获取 HTTP 请求超时秒数（接口级 > 全局级）

    参数:
        interface: 接口定义字典（可能含 timeout 字段）
        globals_dict: 全局配置字典

    返回:
        超时秒数
    """
    if interface and "timeout" in interface:
        return float(interface["timeout"])
    return float(globals_dict.get("timeout", 30))


def _build_request_id(globals_dict: dict) -> str:
    """生成 X-Request-Id 请求追踪标识

    规则:
        - 若 globals.request_id 有自定义前缀，则追加 uuid4 前 12 位
        - 否则使用完整 uuid4

    返回:
        请求追踪 ID 字符串
    """
    custom_id = globals_dict.get("request_id", "")
    if custom_id:
        return f"{custom_id}{uuid.uuid4().hex[:12]}"
    return str(uuid.uuid4())


# ═══════════════════════════════════════════════════════════════════════════════
# HTTP 客户端
# ═══════════════════════════════════════════════════════════════════════════════


class AsyncHTTPClient:
    """异步 HTTP 客户端（每个虚拟用户独立持有）

    用法:
        async with AsyncHTTPClient(globals) as http:
            resp = await http.request("GET", "https://api.example.com/users")
    """

    def __init__(self, globals_dict: dict):
        """初始化 HTTP 客户端

        参数:
            globals_dict: 全局配置字典（含 timeout、verify_ssl、user_agent 等）
        """
        self._globals = globals_dict
        # SSL 验证策略
        self._verify_ssl = _should_verify_ssl(globals_dict)
        # User-Agent（可配置覆盖）
        self._user_agent = globals_dict.get("user_agent", _DEFAULT_USER_AGENT)
        # 响应体最大字节数（0=不限制）
        self._max_response_size = int(globals_dict.get("max_response_size", 10 * 1024 * 1024))
        # Cookie 自动注入开关
        self._cookie_auto_inject = bool(globals_dict.get("cookie_auto_inject", False))
        # httpx 客户端实例（在 __aenter__ 中创建）
        self._client: httpx.AsyncClient | None = None

    async def __aenter__(self):
        """异步上下文管理器入口: 创建 httpx.AsyncClient"""
        limits = httpx.Limits(max_keepalive_connections=20, max_connections=100)
        verify = self._verify_ssl
        if not verify:
            logger.debug("SSL verification disabled")
            verify = False
        self._client = await httpx.AsyncClient(
            limits=limits,
            verify=verify,
            timeout=httpx.Timeout(30.0),  # 连接超时基值
            follow_redirects=False,        # 不自动跟随重定向
        ).__aenter__()
        return self

    async def __aexit__(self, *args):
        """异步上下文管理器出口: 关闭 httpx.AsyncClient"""
        if self._client:
            await self._client.__aexit__(*args)
            self._client = None

    @property
    def cookie_jar(self) -> Any:
        """获取底层 Cookie jar（供 Cookie 自动注入使用）"""
        return self._client.cookies if self._client else None

    def set_cookie(self, name: str, value: str, domain: str = "") -> None:
        """手动向 Cookie jar 设置一个 Cookie

        参数:
            name: Cookie 名称
            value: Cookie 值
            domain: 域名（空则匹配所有）
        """
        if self._client:
            self._client.cookies.set(name, value, domain=domain or "")

    async def request(
        self,
        method: str,
        url: str,
        headers: dict | None = None,
        body: Any = None,
        interface: dict | None = None,
        encrypt_body_method: "EncryptMethod | None" = None,
        decrypt_response_method: "EncryptMethod | None" = None,
    ) -> "HTTPResponse":
        """执行一次 HTTP 请求

        参数:
            method: HTTP 方法（GET/POST/PUT/DELETE/PATCH）
            url: 完整 URL（变量已替换）
            headers: 额外请求头
            body: 请求体（dict 或 str）
            interface: 接口定义（用于获取接口级 timeout 覆盖）
            encrypt_body_method: 整体请求加密方法（可选）
            decrypt_response_method: 整体响应解密方法（可选）

        返回:
            HTTPResponse: 统一响应对象（含状态码/Headers/Body/耗时）

        执行流程:
            1. 生成 X-Request-Id 和超时值
            2. 构建完整 headers（User-Agent + X-Request-Id + 传入 headers）
            3. 序列化 body（JSON/Form/Text，根据 Content-Type 决定）
            4. 若 encrypt_body_method 非空 → 整体加密 body
            5. 发送 HTTP 请求
            6. 读取响应体（若超 max_response_size 则截断）
            7. 若 decrypt_response_method 非空 → 整体解密响应体
            8. 返回统一 HTTPResponse 对象
        """
        if not self._client:
            raise RuntimeError("HTTPClient not initialized, use 'async with' context")

        # 获取超时和请求 ID
        timeout = _get_timeout(interface, self._globals)
        request_id = _build_request_id(self._globals)

        # 构建 headers
        final_headers = self._build_headers(headers or {}, request_id)

        # 序列化 body
        content = self._serialize_body(body, final_headers)

        # ══ 请求整体加密（在序列化之后、发送之前） ══
        if encrypt_body_method is not None and content is not None:
            from encryptor import encrypt_body as _encrypt_body
            if isinstance(content, str):
                content = content.encode("utf-8")
            content = _encrypt_body(content, encrypt_body_method)

        logger.debug(
            "[%s] %s %s (timeout=%ss, verify_ssl=%s)",
            request_id, method, url, timeout, self._verify_ssl,
        )

        try:
            # 发送请求
            resp = await self._client.request(
                method=method,
                url=url,
                headers=final_headers,
                content=content,
                timeout=httpx.Timeout(timeout),
            )

            # 读取响应体（可能截断）
            raw_body = await self._read_response_body(resp)

            # ══ 响应解密（在构建 HTTPResponse 之前） ══
            if decrypt_response_method is not None and raw_body:
                from encryptor import decrypt_body as _decrypt_body
                raw_body = _decrypt_body(raw_body, decrypt_response_method)

            return HTTPResponse(
                status_code=resp.status_code,
                headers=dict(resp.headers),
                body=raw_body,
                elapsed_ms=resp.elapsed.total_seconds() * 1000,
                request_id=request_id,
                text=raw_body.decode("utf-8", errors="replace") if raw_body else "",
            )
        except httpx.TimeoutException:
            # 请求超时
            return HTTPResponse.timeout(timeout, request_id)
        except Exception as e:
            # 其他异常（DNS 解析失败、连接拒绝等）
            return HTTPResponse.error(str(e), request_id)

    def _build_headers(self, extra: dict, request_id: str) -> dict:
        """构建完整的 HTTP 请求头

        自动注入: User-Agent, X-Request-Id
        额外 headers 覆盖默认值。
        """
        headers = {
            "User-Agent": self._user_agent,
            "X-Request-Id": request_id,
        }
        headers.update(extra)
        return headers

    def _serialize_body(self, body: Any, headers: dict) -> bytes | str | None:
        """根据 Content-Type 序列化请求体

        序列化规则:
            - None → 不发送 body
            - bytes/str → 原样发送
            - dict → 根据 Content-Type: JSON (application/json) 或 Form (application/x-www-form-urlencoded)
            - 默认 Content-Type 由 globals.default_content_type 决定（默认 application/json）
        """
        if body is None:
            return None
        if isinstance(body, (bytes, str)):
            return body

        import json as _json
        content_type = headers.get("Content-Type", headers.get("content-type", ""))
        default_ct = self._globals.get("default_content_type", "application/json")

        if "json" in content_type or (not content_type and "json" in default_ct):
            headers.setdefault("Content-Type", "application/json")
            return _json.dumps(body, ensure_ascii=False)
        elif "form" in content_type or (not content_type and "form" in default_ct):
            headers.setdefault("Content-Type", "application/x-www-form-urlencoded")
            from urllib.parse import urlencode
            return urlencode(body)
        return str(body)

    async def _read_response_body(self, resp: httpx.Response) -> bytes:
        """读取响应体（超出 max_response_size 则截断并记录警告）"""
        raw = await resp.aread()
        max_size = self._max_response_size
        if max_size > 0 and len(raw) > max_size:
            logger.warning(
                "[%s] Response body truncated: %d > %d bytes",
                resp.headers.get("x-request-id", "?"), len(raw), max_size,
            )
            return raw[:max_size]
        return raw


# ═══════════════════════════════════════════════════════════════════════════════
# 统一响应对象
# ═══════════════════════════════════════════════════════════════════════════════


class HTTPResponse:
    """统一 HTTP 响应对象

    无论是成功返回、超时还是网络错误，都返回该类型对象，
    通过便捷属性 is_success / is_timeout / is_error / is_auth_failure 判断结果类型。
    """

    def __init__(
        self,
        status_code: int = 0,
        headers: dict | None = None,
        body: bytes | None = None,
        elapsed_ms: float = 0,
        request_id: str = "",
        text: str = "",
    ):
        """初始化响应对象

        参数:
            status_code: HTTP 状态码（0 表示非 HTTP 错误如超时/网络异常）
            headers: 响应头字典
            body: 响应体原始字节
            elapsed_ms: 请求耗时毫秒
            request_id: 请求追踪 ID
            text: 响应体文本（UTF-8 解码，错误替换）
        """
        self.status_code = status_code
        self.headers = headers or {}
        self._body = body or b""
        self.elapsed_ms = elapsed_ms
        self.request_id = request_id
        self.text = text

    def json(self) -> Any:
        """解析响应体为 JSON 对象（解析失败返回空 dict）"""
        import json as _json
        if not self._body:
            return {}
        try:
            return _json.loads(self._body)
        except (_json.JSONDecodeError, ValueError):
            return {}

    @property
    def body_bytes(self) -> bytes:
        """响应体原始字节"""
        return self._body

    @property
    def is_success(self) -> bool:
        """是否成功（状态码 2xx）"""
        return 200 <= self.status_code < 300

    @property
    def is_timeout(self) -> bool:
        """是否超时（status_code=0 且 text 含 timeout）"""
        return self.status_code == 0 and "timeout" in self.text.lower()

    @property
    def is_error(self) -> bool:
        """是否网络错误（status_code=0 且非超时）"""
        return self.status_code == 0 and not self.is_timeout

    @property
    def is_auth_failure(self) -> bool:
        """是否认证失败（HTTP 401）"""
        return self.status_code == 401

    @classmethod
    def timeout(cls, timeout_value: float, request_id: str) -> "HTTPResponse":
        """工厂方法：创建超时响应"""
        return cls(
            status_code=0,
            elapsed_ms=timeout_value * 1000,
            request_id=request_id,
            text=f"timeout after {timeout_value}s",
        )

    @classmethod
    def error(cls, message: str, request_id: str) -> "HTTPResponse":
        """工厂方法：创建网络错误响应"""
        return cls(status_code=0, request_id=request_id, text=f"error: {message}")
