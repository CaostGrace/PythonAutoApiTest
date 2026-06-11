"""异步 HTTP 客户端封装（基于 httpx）"""

import uuid
import logging
import ssl
import os
from typing import Any

import httpx

logger = logging.getLogger(__name__)

_DEFAULT_USER_AGENT = "auto-test-framework/1.0"


# ─── 配置解析 ──────────────────────────────────────────────────────────────────


def _should_verify_ssl(globals_dict: dict) -> bool:
    """确定 SSL 验证策略"""
    if "verify_ssl" in globals_dict:
        return bool(globals_dict["verify_ssl"])
    env_val = os.environ.get("PYTHONHTTPSVERIFY", "1").lower()
    return env_val not in ("0", "false", "no", "off")


def _get_timeout(interface: dict | None, globals_dict: dict) -> float:
    """获取请求超时（接口级 > 全局级）"""
    if interface and "timeout" in interface:
        return float(interface["timeout"])
    return float(globals_dict.get("timeout", 30))


def _build_request_id(globals_dict: dict) -> str:
    """生成 X-Request-Id"""
    custom_id = globals_dict.get("request_id", "")
    if custom_id:
        return f"{custom_id}{uuid.uuid4().hex[:12]}"
    return str(uuid.uuid4())


# ─── Client 创建 ────────────────────────────────────────────────────────────────


class AsyncHTTPClient:
    """异步 HTTP 客户端

    每个虚拟用户持有独立实例，拥有自己的 Cookie jar 和 User-Agent。
    """

    def __init__(self, globals_dict: dict):
        self._globals = globals_dict
        self._verify_ssl = _should_verify_ssl(globals_dict)
        self._user_agent = globals_dict.get("user_agent", _DEFAULT_USER_AGENT)
        self._max_response_size = int(globals_dict.get("max_response_size", 10 * 1024 * 1024))
        self._cookie_auto_inject = bool(globals_dict.get("cookie_auto_inject", False))
        self._client: httpx.AsyncClient | None = None

    async def __aenter__(self):
        limits = httpx.Limits(max_keepalive_connections=20, max_connections=100)
        verify = self._verify_ssl
        if not verify:
            logger.debug("SSL verification disabled")
            verify = False
        self._client = await httpx.AsyncClient(
            limits=limits,
            verify=verify,
            timeout=httpx.Timeout(30.0),
            follow_redirects=False,
        ).__aenter__()
        return self

    async def __aexit__(self, *args):
        if self._client:
            await self._client.__aexit__(*args)
            self._client = None

    @property
    def cookie_jar(self) -> Any:
        """获取底层 Cookie jar（供 Cookie 自动注入使用）"""
        return self._client.cookies if self._client else None

    def set_cookie(self, name: str, value: str, domain: str = "") -> None:
        """手动设置 Cookie"""
        if self._client:
            self._client.cookies.set(name, value, domain=domain or "")

    async def request(
        self,
        method: str,
        url: str,
        headers: dict | None = None,
        body: Any = None,
        interface: dict | None = None,
    ) -> "HTTPResponse":
        """执行一次 HTTP 请求并返回统一响应对象"""
        if not self._client:
            raise RuntimeError("HTTPClient not initialized, use 'async with' context")

        timeout = _get_timeout(interface, self._globals)
        request_id = _build_request_id(self._globals)

        # 构建 headers
        final_headers = self._build_headers(headers or {}, request_id)

        # 序列化 body
        content = self._serialize_body(body, final_headers)

        logger.debug(
            "[%s] %s %s (timeout=%ss, verify_ssl=%s)",
            request_id, method, url, timeout, self._verify_ssl,
        )

        try:
            resp = await self._client.request(
                method=method,
                url=url,
                headers=final_headers,
                content=content,
                timeout=httpx.Timeout(timeout),
            )

            # 读取并截断响应体
            raw_body = await self._read_response_body(resp)

            return HTTPResponse(
                status_code=resp.status_code,
                headers=dict(resp.headers),
                body=raw_body,
                elapsed_ms=resp.elapsed.total_seconds() * 1000,
                request_id=request_id,
                text=raw_body.decode("utf-8", errors="replace") if raw_body else "",
            )
        except httpx.TimeoutException:
            return HTTPResponse.timeout(timeout, request_id)
        except Exception as e:
            return HTTPResponse.error(str(e), request_id)

    def _build_headers(self, extra: dict, request_id: str) -> dict:
        headers = {
            "User-Agent": self._user_agent,
            "X-Request-Id": request_id,
        }
        headers.update(extra)
        return headers

    def _serialize_body(self, body: Any, headers: dict) -> bytes | str | None:
        if body is None:
            return None
        if isinstance(body, (bytes, str)):
            return body
        content_type = headers.get("Content-Type", headers.get("content-type", ""))
        default_ct = self._globals.get("default_content_type", "application/json")

        import json
        if "json" in content_type or (not content_type and "json" in default_ct):
            headers.setdefault("Content-Type", "application/json")
            return json.dumps(body, ensure_ascii=False)
        elif "form" in content_type or (not content_type and "form" in default_ct):
            headers.setdefault("Content-Type", "application/x-www-form-urlencoded")
            from urllib.parse import urlencode
            return urlencode(body)
        return str(body)

    async def _read_response_body(self, resp: httpx.Response) -> bytes:
        """读取响应体，超出 max_response_size 则截断"""
        raw = await resp.aread()
        max_size = self._max_response_size
        if max_size > 0 and len(raw) > max_size:
            logger.warning(
                "[%s] Response body truncated: %d > %d bytes",
                resp.headers.get("x-request-id", "?"), len(raw), max_size,
            )
            return raw[:max_size]
        return raw


# ─── 统一响应对象 ──────────────────────────────────────────────────────────────


class HTTPResponse:
    """统一 HTTP 响应对象（成功/超时/错误均返回此类型）"""

    def __init__(
        self,
        status_code: int = 0,
        headers: dict | None = None,
        body: bytes | None = None,
        elapsed_ms: float = 0,
        request_id: str = "",
        text: str = "",
    ):
        self.status_code = status_code
        self.headers = headers or {}
        self._body = body or b""
        self.elapsed_ms = elapsed_ms
        self.request_id = request_id
        self.text = text

    def json(self) -> Any:
        """尝试解析为 JSON"""
        import json
        return json.loads(self._body) if self._body else {}

    @property
    def body_bytes(self) -> bytes:
        return self._body

    @property
    def is_success(self) -> bool:
        return 200 <= self.status_code < 300

    @property
    def is_timeout(self) -> bool:
        return self.status_code == 0 and "timeout" in self.text.lower()

    @property
    def is_error(self) -> bool:
        return self.status_code == 0 and not self.is_timeout

    @property
    def is_auth_failure(self) -> bool:
        return self.status_code == 401

    @classmethod
    def timeout(cls, timeout_value: float, request_id: str) -> "HTTPResponse":
        return cls(status_code=0, elapsed_ms=timeout_value * 1000,
                   request_id=request_id, text=f"timeout after {timeout_value}s")

    @classmethod
    def error(cls, message: str, request_id: str) -> "HTTPResponse":
        return cls(status_code=0, request_id=request_id, text=f"error: {message}")
