## ADDED Requirements

### Requirement: 加密方法注册
系统 SHALL 支持在 YAML 顶级字段 `encrypt_methods` 注册加密方法，通过方法名在接口和步骤中引用。内置类型：`rsa`（RSA 非对称加密）、`aes`（AES 对称加密）、`hash`（哈希摘要）、`custom`（自定义 Python 模块）。

#### Scenario: 注册 RSA 加密方法
- **WHEN** `encrypt_methods` 中注册 `rsa_login: {type: rsa, public_key: "./keys/public.pem"}`
- **THEN** 接口可通过 `encrypt_fields: [{field: "password", method: "rsa_login"}]` 引用

#### Scenario: AES 密钥环境变量注入
- **WHEN** 注册 `aes_body: {type: aes, key: "${AES_KEY}", mode: ecb, encoding: base64}`
- **THEN** 系统从环境变量读取 `AES_KEY` 作为加密密钥

### Requirement: 字段级请求加密
系统 SHALL 在变量解析和 body 合并完成后，按接口或步骤的 `encrypt_fields` 规则逐个加密指定字段。支持 `a.b.c` 点分路径访问嵌套 dict 值，同一字段可多次处理（如先 RSA 加密再 MD5 签名）。

#### Scenario: 加密登录密码
- **WHEN** body 为 `{username: "alice", password: "pass123"}`，`encrypt_fields: [{field: "password", method: "rsa_login"}]`
- **THEN** HTTP 请求发出时 password 字段为 RSA 加密后的 base64 字符串

#### Scenario: 嵌套字段加密
- **WHEN** body 为 `{user: {idCard: "123456"}}`，`encrypt_fields: [{field: "user.idCard", method: "rsa_login"}]`
- **THEN** 系统按 `body["user"]["idCard"]` 路径定位并加密

#### Scenario: 加密失败行为
- **WHEN** RSA 公钥文件不存在
- **THEN** 加密失败 → 停止该用户并报错，不发送未经加密的明文

### Requirement: 请求整体加密
系统 SHALL 支持 `encrypt_body` 配置对整个序列化后的请求体做加密（在 `encrypt_fields` 之后执行，若两者同时配置）。

#### Scenario: 整体 AES 加密
- **WHEN** 接口配置 `encrypt_body: {enabled: true, method: "aes_body"}`
- **THEN** 序列化后的完整 body 用 AES 加密后再发送

### Requirement: 整体响应解密
系统 SHALL 在 HTTP 响应体读取后、构建 `HTTPResponse` 对象前，若接口配置 `decrypt_response.enabled: true`，则解密整个响应体。解密后的数据用于后续 extract 和 assert。

#### Scenario: 解密加密响应
- **WHEN** 接口配置 `decrypt_response: {enabled: true, method: "aes_body"}`，服务端返回 AES 加密的响应
- **THEN** `response.json()` 和 `response.text` 均为解密后的明文，extract 和 assert 正常使用

### Requirement: 字段级响应解密
系统 SHALL 支持 `decrypt_response.fields` 配置解密响应 JSON 中的指定字段，并将解密结果注入变量池（`extract_to` 指定变量名）。

#### Scenario: 解密响应中的加密 payload
- **WHEN** 响应为 `{"code": 0, "data": {"payload": "base64..."}}`，配置 `decrypt_response.fields: [{field: "data.payload", method: "aes_body", extract_to: "decrypted"}]`
- **THEN** 解密后的数据注入用户变量池 `decrypted`，后续步骤可引用 `{{step_id.decrypted}}`

### Requirement: Hash 摘要
系统 SHALL 支持 `type: hash` 对字段值做哈希摘要，支持 `md5`、`sha256`、`sha512` 算法，结果按 `encoding`（base64/hex）编码。

#### Scenario: 密码 MD5 签名
- **WHEN** `encrypt_fields: [{field: "password", method: "sign_md5"}]`，method 配置 `type: hash, algorithm: md5, encoding: hex`
- **THEN** password 字段替换为 MD5 哈希的 hex 字符串

### Requirement: 自定义加密模块
系统 SHALL 支持 `type: custom`，通过 `module` 和 `func` 指定外部 Python 加密函数。

#### Scenario: 自定义 SM4 加密
- **WHEN** `encrypt_methods` 注册 `sm4_custom: {type: custom, module: "encryptors.sm4", func: "encrypt_sm4"}`
- **THEN** 系统动态导入 `encryptors.sm4.encrypt_sm4(value, key, **kwargs)` 执行加密

### Requirement: 步骤级加密覆盖
系统 SHALL 支持步骤级 `encrypt_fields`、`encrypt_body`、`decrypt_response` 配置，完全替换接口定义的同名字段。

#### Scenario: 步骤覆盖加密方式
- **WHEN** 接口定义了 `encrypt_fields: [{field: "password", method: "rsa_login"}]`，步骤定义 `encrypt_fields: [{field: "password", method: "aes_body"}]`
- **THEN** 该步骤使用 AES 加密而非接口定义的 RSA
