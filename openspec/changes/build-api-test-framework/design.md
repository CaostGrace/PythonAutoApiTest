## Context

从零构建一个 Python 3.10+ 接口自动化测试框架，YAML 配置文件驱动，无需编写 Python 代码（除可选断言脚本）。核心场景：模拟多个独立用户并发执行业务流程，验证接口正确性和系统稳定性，产出 CI 可消费的报告。

## Goals / Non-Goals

**Goals:**
- 纯 YAML 配置（globals + interfaces + test_plan/test_plans），零代码执行
- 账号池管理：CSV 加载 → 独占分配 → 批次结束统一回收
- asyncio 协程并发，单机 ≥200 虚拟用户
- 变量解析引擎：`{{...}}` 占位符、`|random`、内置函数，每次 repeat 独立解析
- 断言引擎：7 种内置 + 自定义注册引用（`ref:`），启动时编译期校验
- 自动重登 + 独立 `login_retry`，固定延迟 `retry_delay`
- HTML（11 模块卡片）+ JSON（完整 Schema）双报告
- Jenkinsfile + test_suites.yaml 多计划多选 CI 集成
- 优雅退出：Ctrl+C 等待当前批次 → 生成部分报告 → 统一回收

**Non-Goals:**
- 分布式执行
- Web UI / REST API
- 数据库数据验证
- WebSocket/gRPC/Dubbo 协议
- 测试计划继承/import
- HTTP 代理/重定向跟随
- 多文件上传
- setup/teardown 钩子（预留扩展槽）

## Decisions

### 1. 模块拆分（SOLID）

```
config_loader.py    —— 加载 YAML，启动编译期校验
├── executor.py     —— 批次调度：拆分 rounds → batches，协程启动，优雅退出
├── account_pool.py —— 账号池全生命周期（独立模块，asyncio.Lock 保证线程安全）
├── user_runner.py  —— 单用户执行器：顺序执行步骤、重试、重登协调
│   ├── variable_resolver.py —— 变量解析（每次 repeat 独立解析）
│   ├── http_client.py       —— httpx 异步 HTTP 封装
│   ├── extractor.py         —— 响应提取（5 种类型）
│   └── assertor.py          —— 断言引擎（内置 + 自定义 ref）
├── reporter.py      —— 报告编排：JSON 序列化
├── html_reporter.py —— HTML 渲染：Jinja2 模板 + 脱敏 + 图表
├── logger.py        —— logging 配置
└── exceptions.py    —— 自定义异常
```

**理由**：单一职责 —— account_pool 有独立状态机和并发安全要求；html_reporter 的模板引擎可独立替换；utils 碎片函数归入各自领域模块。executor 保留"批次拆分 + 并发启动"强耦合部分。

### 2. 并发模型：asyncio

使用 `asyncio.gather` 启 N 个协程（每个虚拟用户），批次间串行。斜坡启动通过 `asyncio.sleep(--ramp-up)` 间隔启动控制。

### 3. 账号池状态机

```
idle → allocated（取出）→ active（登录成功填充 session）
                            │
                            ├─ 登录失败（login_retry 耗尽）→ discarded
                            │
                            └─ 批次结束 → recycle_all_active → idle（清 session）
```

session 在登录成功到批次结束期间全程保持，仅在 `recycle_all_active()` 时统一清空（token/Cookie jar/所有提取变量）。丢弃不可逆。

### 4. 变量解析优先级

每次 repeat 独立解析，查找链：
1. 当前步骤 `params` 注入（覆盖同名变量）
2. 用户变量池：is_login 提升 + CSV 自动注入 + globals 注入
3. 步骤级变量（仅 `{{step_id.var}}` 引用）

内置函数 `$now`/`$random`/`$sequence` 每次替换生成新值。

新增 `{{dict_key.sub_key}}` 模式：当变量引用为 `xxx.yyy` 格式且 `xxx` 不为 `step_` 前缀时，检查 `user_variables[xxx]` 是否为 dict，若是则返回 `user_variables[xxx][yyy]`。主要用于 `{{base_urls.payment}}` 多域名场景。

### 5. 报告架构

JSON → HTML 单向数据流。`reporter.py` 编排数据收集后先写 `report.json`，`html_reporter.py` 用 Jinja2 渲染。HTML 是完整独立文件（内嵌 CSS/JS/数据），无需外部服务器。敏感字段通过 `sensitive_fields` 通配符匹配脱敏。

### 6. 重试策略

固定延迟 `retry_delay`（默认 1s）。401 响应先走自动重登（1 次，不计 `retry`），失败后再走 `retry`。登录接口有独立 `login_retry`。

### 7. 启动校验

任何 HTTP 请求前执行：
- 接口存在性检查（遍历步骤 `interface` 是否在 `interfaces` 中定义）
- 循环依赖检测（Kahn 拓扑排序，不通过立即退出 exit 1）

### 8. Cookie 管理

两种注入模式，可同时使用：
- **手动注入**：通过 `{{step_id.cookie_name}}` 显式写入 headers/body，精确控制
- **自动注入**：`cookie_auto_inject: true` 时，框架自动将已提取 Cookie 写入 httpx Cookie jar

理由：手动模式适合需要选择性携带 Cookie 的场景（如跨域），自动模式适合模拟浏览器会话保持。

### 9. 全局配置项（globals）

```
globals:
  base_url, timeout, user_timeout       # 核心运行时
  default_content_type: "application/json"  # 默认序列化
  max_response_size: 10485760           # 10 MB 上限，0=不限
  verify_ssl: <env_or_config>          # 环境变量优先，配置文件覆盖
  user_agent: "auto-test-framework/..."  # 默认含框架版本
  cookie_auto_inject: false             # Cookie 自动注入开关
  verbose_request_log: false            # 逐请求详细日志
  sensitive_fields: ["password", "*token*"]  # 报告脱敏，不配则不脱敏
  request_id: <uuid4>                   # X-Request-Id 请求追踪
```

### 10. 环境切换

两种方式可混用：
- `test_suites.yaml` 的 `env_overrides` 字段（CI 编排用，JSON 传递）
- `--env key=value` CLI 短格式（手动运行友好）

优先顺序：`--env` CLI > `env_overrides` > `globals` 文件值。

### 11. 加密/解密

新增 `encryptor.py` 模块，在 `http_client.py` 和 `user_runner.py` 的 hook 点注入加解密逻辑。

**加密方法注册**: YAML 顶级字段 `encrypt_methods`，method name → {type, key, encoding, ...}。

**请求加密 hook 点**:
- 字段级：`user_runner._execute_single_step()` — body 深度合并后，按 `encrypt_fields` 规则逐个加密字段（支持 `a.b.c` 嵌套路径）
- 整体加密：`http_client.request()` — `_serialize_body()` 之后、发送请求之前，按 `encrypt_body.method` 加密全部内容

**响应解密 hook 点**:
- 整体解密：`http_client.request()` — `_read_response_body()` 之后、构建 `HTTPResponse` 之前
- 字段解密：`user_runner._execute_single_step()` — 接收 `HTTPResponse` 后，按 `decrypt_response.fields` 解密指定字段并注入变量池

**编码格式**: 加密结果支持 `base64`（JSON 友好，+33%）和 `hex`（调试友好，+100%），用户可配置。

**失败行为**: 加密/解密失败 → stop，停止该用户并报错（不允许明文兜底）。

**依赖**: `cryptography` 库（内置 RSA/AES），`hashlib` 标准库（内置 Hash），`type: custom` 支持外挂 Python 模块。

## Risks / Trade-offs

| Risk | Mitigation |
|---|---|
| `type: script` 在 Jenkins slave 上执行 Python 代码，等同于给 commit 权限的人 RCE | 限制 script 为纯表达式（不支持 import/exec），文档注明仅受信仓库使用 |
| asyncio 单线程下 200 虚拟用户的 GIL 可能成为瓶颈 | httpx 异步 I/O 不阻塞线程，CPU 密集在断言/报告阶段，不影响并发 HTTP 吞吐 |
| YAML 配置文件膨胀导致可维护性下降 | `test_plans` 多命名计划共享 interfaces，`test_suites.yaml` 解耦 CI 编排 |
| 账号池状态机在高并发下 race condition | `asyncio.Lock` 单线程无竞争，acquire/recycle 均为同步操作 |
| `|random` 从空列表取值 → 用户失败 | 启动时不做此检测（列表值依赖运行时响应），运行时明确报错并停止该用户 |
| 报告文件命名含时间戳，磁盘累积 | 报告目录由用户管理，框架不主动清理 |
