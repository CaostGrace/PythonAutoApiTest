"""加密/解密引擎 — RSA/AES/Hash 内置 + 自定义模块

本模块负责:
1. 加密方法注册表管理（EncryptorRegistry）
2. 内置 RSA 非对称加密（cryptography 库）
3. 内置 AES 对称加密（支持 ECB/CBC 模式，key 支持 ${ENV} 注入）
4. 内置 Hash 摘要（hashlib 标准库，md5/sha256/sha512）
5. 字段级请求加密（支持 a.b.c 嵌套路径）
6. 整体请求加密 / 响应解密
7. 字段级响应解密（解密结果注入变量池）
8. 自定义加密模块动态导入（importlib）

Hook 点:
    请求加密: user_runner._execute_single_step() — body 合并后
    整体加密: http_client.request() — _serialize_body() 之后
    响应解密: http_client.request() — _read_response_body() 之后
"""

import base64
import binascii
import hashlib
import importlib
import logging
import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from exceptions import ConfigError

logger = logging.getLogger(__name__)

# ${ENV_VAR} 环境变量引用模式
_ENV_PATTERN = re.compile(r"\$\{(\w+)\}")


# ═══════════════════════════════════════════════════════════════════════════════
# 数据结构
# ═══════════════════════════════════════════════════════════════════════════════


@dataclass
class EncryptMethod:
    """单个加密方法定义"""
    name: str                                    # 方法名（供接口引用）
    type: str                                    # rsa / aes / hash / custom
    encoding: str = "base64"                     # base64 / hex
    # RSA 专用
    public_key: str = ""
    private_key: str = ""
    # AES 专用
    key: str = ""                                # 支持 ${ENV} 注入
    mode: str = "ecb"                            # ecb / cbc
    iv: str = ""                                 # CBC 模式 IV
    # Hash 专用
    algorithm: str = "md5"                       # md5 / sha256 / sha512
    # Custom 专用
    module: str = ""
    func: str = ""
    # 其他
    extra: dict = field(default_factory=dict)


class EncryptorRegistry:
    """加密方法注册表

    从 YAML 的 encrypt_methods 字段解析方法列表，按名称索引。
    """

    def __init__(self, methods: list[dict] | None = None):
        self._methods: dict[str, EncryptMethod] = {}
        if methods:
            for m in methods:
                name = m.get("name", "")
                if not name:
                    raise ConfigError("encrypt_methods entry missing 'name'")
                self._methods[name] = EncryptMethod(
                    name=name,
                    type=m.get("type", "").lower(),
                    encoding=m.get("encoding", "base64"),
                    public_key=m.get("public_key", ""),
                    private_key=m.get("private_key", ""),
                    key=self._resolve_env(m.get("key", "")),
                    mode=m.get("mode", "ecb"),
                    iv=m.get("iv", ""),
                    algorithm=m.get("algorithm", "md5"),
                    module=m.get("module", ""),
                    func=m.get("func", ""),
                    extra={k: v for k, v in m.items()
                           if k not in ("name", "type", "encoding", "public_key",
                                        "private_key", "key", "mode", "iv",
                                        "algorithm", "module", "func")},
                )

    def get(self, name: str) -> EncryptMethod:
        """按名称获取加密方法"""
        if name not in self._methods:
            raise ConfigError(f"Encryption method '{name}' not found in encrypt_methods")
        return self._methods[name]

    @staticmethod
    def _resolve_env(value: str) -> str:
        """解析 ${ENV_VAR} 环境变量引用

        如 key: "${AES_KEY}" → 从 os.environ 读取 AES_KEY
        """
        def _replacer(m):
            return os.environ.get(m.group(1), "")
        return _ENV_PATTERN.sub(_replacer, value)


# ═══════════════════════════════════════════════════════════════════════════════
# 内置加密实现
# ═══════════════════════════════════════════════════════════════════════════════


def _rsa_encrypt(value: str, method: EncryptMethod) -> str:
    """RSA 非对称加密

    参数:
        value: 明文字符串
        method: 加密方法（含 public_key 路径）

    返回:
        Base64/Hex 编码的密文
    """
    from cryptography.hazmat.primitives import serialization, hashes
    from cryptography.hazmat.primitives.asymmetric import padding

    key_path = Path(method.public_key)
    if not key_path.exists():
        raise ConfigError(f"RSA public key file not found: {key_path}")

    with open(key_path, "rb") as f:
        public_key = serialization.load_pem_public_key(f.read())

    encrypted = public_key.encrypt(
        value.encode("utf-8"),
        padding.PKCS1v15(),
    )
    return _encode_bytes(encrypted, method.encoding)


def _rsa_decrypt(value: str, method: EncryptMethod) -> str:
    """RSA 解密"""
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import padding

    key_path = Path(method.private_key or method.public_key)
    if not key_path.exists():
        raise ConfigError(f"RSA key file not found: {key_path}")

    with open(key_path, "rb") as f:
        private_key = serialization.load_pem_private_key(f.read(), password=None)

    decrypted = private_key.decrypt(
        _decode_bytes(value, method.encoding),
        padding.PKCS1v15(),
    )
    return decrypted.decode("utf-8")


def _aes_encrypt(value: str, method: EncryptMethod) -> str:
    """AES 对称加密

    参数:
        value: 明文字符串
        method: 加密方法（含 key, mode, iv）

    返回:
        Base64/Hex 编码的密文
    """
    from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

    key_bytes = method.key.encode("utf-8")
    # 自动补齐 key 到合法长度
    key_bytes = _pad_key(key_bytes)

    if method.mode == "cbc":
        iv_bytes = method.iv.encode("utf-8") if method.iv else b"\x00" * 16
        iv_bytes = iv_bytes[:16].ljust(16, b"\x00")
        cipher = Cipher(algorithms.AES(key_bytes), modes.CBC(iv_bytes))
    else:
        cipher = Cipher(algorithms.AES(key_bytes), modes.ECB())

    encryptor = cipher.encryptor()
    data = value.encode("utf-8")
    # PKCS7 padding
    block_size = 16
    pad_len = block_size - (len(data) % block_size)
    data += bytes([pad_len] * pad_len)
    encrypted = encryptor.update(data) + encryptor.finalize()
    return _encode_bytes(encrypted, method.encoding)


def _aes_decrypt(value: str, method: EncryptMethod) -> str:
    """AES 解密"""
    from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

    key_bytes = method.key.encode("utf-8")
    key_bytes = _pad_key(key_bytes)

    if method.mode == "cbc":
        iv_bytes = method.iv.encode("utf-8") if method.iv else b"\x00" * 16
        iv_bytes = iv_bytes[:16].ljust(16, b"\x00")
        cipher = Cipher(algorithms.AES(key_bytes), modes.CBC(iv_bytes))
    else:
        cipher = Cipher(algorithms.AES(key_bytes), modes.ECB())

    decryptor = cipher.decryptor()
    data = _decode_bytes(value, method.encoding)
    decrypted = decryptor.update(data) + decryptor.finalize()
    # Remove PKCS7 padding
    pad_len = decrypted[-1]
    return decrypted[:-pad_len].decode("utf-8")


def _hash_digest(value: str, method: EncryptMethod) -> str:
    """哈希摘要

    参数:
        value: 明文字符串
        method: 加密方法（含 algorithm, encoding）

    返回:
        Base64/Hex 编码的哈希值
    """
    algo = method.algorithm.lower()
    if algo == "md5":
        h = hashlib.md5(value.encode("utf-8"))
    elif algo == "sha256":
        h = hashlib.sha256(value.encode("utf-8"))
    elif algo == "sha512":
        h = hashlib.sha512(value.encode("utf-8"))
    else:
        raise ConfigError(f"Unsupported hash algorithm: {algo}")
    return _encode_bytes(h.digest(), method.encoding)


def _custom_encrypt(value: str, method: EncryptMethod) -> str:
    """自定义加密函数（动态导入外部模块）

    参数:
        value: 明文字符串
        method: 加密方法（含 module, func, extra）

    返回:
        加密结果字符串
    """
    try:
        mod = importlib.import_module(method.module)
        func = getattr(mod, method.func)
        return func(value, **method.extra)
    except ImportError:
        raise ConfigError(f"Custom encrypt module not found: {method.module}")
    except AttributeError:
        raise ConfigError(f"Function '{method.func}' not found in module '{method.module}'")


# ═══════════════════════════════════════════════════════════════════════════════
# 编码工具
# ═══════════════════════════════════════════════════════════════════════════════


def _encode_bytes(data: bytes, encoding: str) -> str:
    """将字节按指定编码转为字符串"""
    if encoding == "hex":
        return binascii.hexlify(data).decode("ascii")
    return base64.b64encode(data).decode("ascii")


def _decode_bytes(data: str, encoding: str) -> bytes:
    """将字符串按指定编码还原为字节"""
    if encoding == "hex":
        return binascii.unhexlify(data)
    return base64.b64decode(data)


def _pad_key(key: bytes) -> bytes:
    """将 AES key 补齐到合法长度（16/24/32 bytes）"""
    if len(key) >= 32:
        return key[:32]
    if len(key) >= 24:
        return key[:24]
    return key.ljust(16, b"\x00")


# ═══════════════════════════════════════════════════════════════════════════════
# 公共 API
# ═══════════════════════════════════════════════════════════════════════════════


def encrypt_value(value: str, method: EncryptMethod) -> str:
    """对单个值执行加密/哈希

    参数:
        value: 明文字符串
        method: 加密方法对象

    返回:
        加密/哈希后的字符串
    """
    if method.type == "rsa":
        return _rsa_encrypt(value, method)
    if method.type == "aes":
        return _aes_encrypt(value, method)
    if method.type == "hash":
        return _hash_digest(value, method)
    if method.type == "custom":
        return _custom_encrypt(value, method)
    raise ConfigError(f"Unsupported encryption type: {method.type}")


def decrypt_value(value: str, method: EncryptMethod) -> str:
    """对单个值执行解密

    参数:
        value: 密文字符串
        method: 加密方法对象

    返回:
        解密后的明文字符串
    """
    if method.type == "rsa":
        return _rsa_decrypt(value, method)
    if method.type == "aes":
        return _aes_decrypt(value, method)
    raise ConfigError(f"Decryption not supported for type: {method.type}")


def encrypt_fields(
    body: dict,
    rules: list[dict],
    registry: EncryptorRegistry,
) -> dict:
    """按规则对 body 中的指定字段执行加密

    参数:
        body: 请求体字典（已合并步骤/接口定义）
        rules: encrypt_fields 规则列表 [{field, method}]
        registry: 加密方法注册表

    返回:
        加密后的 body 字典（原地修改）

    规则:
        - field 支持 a.b.c 嵌套路径
        - 多条规则按顺序执行（同一字段可多次处理）
        - 加密失败 → 抛出 ConfigError，停止该用户
    """
    for rule in rules:
        field_path = rule.get("field", "")
        method_name = rule.get("method", "")
        method = registry.get(method_name)

        # 按点分路径定位嵌套字段
        parts = field_path.split(".")
        target = body
        for i, part in enumerate(parts[:-1]):
            if isinstance(target, dict) and part in target:
                target = target[part]
            else:
                raise ConfigError(
                    f"Field '{field_path}' not found in body at '{'.'.join(parts[:i+1])}'"
                )

        last_key = parts[-1]
        if not isinstance(target, dict) or last_key not in target:
            raise ConfigError(f"Field '{field_path}' not found in body")

        original = str(target[last_key])
        try:
            encrypted = encrypt_value(original, method)
            target[last_key] = encrypted
            logger.debug("Encrypted field '%s' (%s): %s → %s...",
                          field_path, method_name, original[:20], encrypted[:30])
        except Exception as e:
            raise ConfigError(f"Encryption failed for field '{field_path}': {e}")

    return body


def decrypt_fields(
    response_body: dict,
    rules: list[dict],
    registry: EncryptorRegistry,
) -> dict[str, Any]:
    """解密响应中的指定字段，注入变量池

    参数:
        response_body: 响应 JSON 字典
        rules: decrypt_response.fields 规则列表 [{field, method, extract_to}]
        registry: 加密方法注册表

    返回:
        {extract_to: decrypted_value} 变量注入映射
    """
    extracted: dict[str, Any] = {}

    for rule in rules:
        field_path = rule.get("field", "")
        method_name = rule.get("method", "")
        extract_to = rule.get("extract_to", field_path)
        method = registry.get(method_name)

        # 定位嵌套字段
        parts = field_path.split(".")
        target = response_body
        for part in parts[:-1]:
            if isinstance(target, dict) and part in target:
                target = target[part]
            else:
                raise ConfigError(f"Response field '{field_path}' not found")

        last_key = parts[-1]
        if not isinstance(target, dict) or last_key not in target:
            raise ConfigError(f"Response field '{field_path}' not found")

        try:
            decrypted = decrypt_value(str(target[last_key]), method)
            extracted[extract_to] = decrypted
            logger.debug("Decrypted response field '%s' → '%s'", field_path, extract_to)
        except Exception as e:
            raise ConfigError(f"Response decryption failed for field '{field_path}': {e}")

    return extracted


def encrypt_body(raw_body: bytes, method: EncryptMethod) -> bytes:
    """对整个请求体做加密（返回字节，由 http_client 发送）"""
    try:
        encrypted = encrypt_value(raw_body.decode("utf-8", errors="replace"), method)
        return encrypted.encode("utf-8")
    except Exception as e:
        raise ConfigError(f"Body encryption failed: {e}")


def decrypt_body(raw_body: bytes, method: EncryptMethod) -> bytes:
    """对整个响应体做解密（返回明文字节）"""
    try:
        decrypted = decrypt_value(raw_body.decode("utf-8", errors="replace"), method)
        return decrypted.encode("utf-8")
    except Exception as e:
        raise ConfigError(f"Response decryption failed: {e}")
