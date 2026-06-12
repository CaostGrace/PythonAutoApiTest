# API 自动化测试框架

轻量级、YAML 驱动、CLI 入口、支持 CI 集成的 Python 接口自动化测试框架。

---

## 目录

- [特性](#特性)
- [快速开始](#快速开始)
- [CLI 参数参考](#cli-参数参考)
- [配置文件指南](#配置文件指南)
  - [globals 全局配置](#globals-全局配置)
  - [interfaces 接口定义](#interfaces-接口定义)
  - [测试计划](#测试计划-test_plan--test_plans)
  - [步骤配置](#步骤配置)
  - [变量系统](#变量系统)
  - [响应提取 extract](#响应提取-extract)
  - [断言系统](#断言系统)
  - [加密解密](#加密解密)
  - [账号文件 CSV](#账号文件-csv)
- [test_suites.yaml](#test_suitesyaml)
- [完整配置示例](#完整配置示例)
- [目录结构](#目录结构)
- [技术栈](#技术栈)

---

## 特性

| 能力 | 说明 |
|---|---|
| 纯 YAML 配置 | 接口定义、测试计划、断言规则全部 YAML 化，无需编码 |
| 多命名计划 | 一个文件可包含多个测试计划（`test_plans`），共享接口定义 |
| 账号池管理 | CSV 加载 → 独占分配 → 批次结束统一回收 |
| asyncio 并发 | 单机支持 ≥200 虚拟用户并行执行 |
| 变量引擎 | `{{}}` 占位符、`|random` 修饰符、内置函数 `$now/$random/$sequence` |
| 多域名 | `globals.base_urls` 命名 URL 映射 + `{{base_urls.xxx}}` 引用 |
| 断言系统 | 7 种内置断言 + `custom_assertions` 自定义注册 + 11 种操作符 |
| 编译期校验 | 启动时检测接口引用、循环依赖，不通过立即退出 |
| 自动重登 | 401 响应自动用原账号重登 |
| 加密/解密 | RSA / AES / Hash 内置 + 自定义模块，请求加密 + 响应解密 |
| HTML 提取 | CSS 选择器从网页提取 CSRF token 等标签数据 |
| 双格式报告 | HTML（卡片布局）+ JSON（完整 Schema） |
| CI/CD 集成 | Jenkinsfile + test_suites.yaml 多计划动态选择 |

---

## 快速开始

```bash
# 1. 初始化虚拟环境
# Windows: .\setup_venv.ps1
# Linux:   bash setup_venv.sh

# 2. 激活虚拟环境
# Windows: .venv\Scripts\Activate.ps1
# Linux:   source .venv/bin/activate

# 3. 运行测试（默认 plan.yaml + accounts.csv）
python runner.py

# 4. 列出可用计划
python runner.py --list-plans
python runner.py --list-plans --json
```

---

## CLI 参数参考

| 参数 | 类型 | 默认值 | 说明 |
|---|---|---|---|
| `--plan` | str | `./plan.yaml` | 测试计划 YAML 文件路径 |
| `--plan-name` | str | 第一个计划 | 指定 `test_plans` 中的命名计划 |
| `--list-plans` | flag | — | 列出所有可用计划并退出 |
| `--json` | flag | — | 配合 `--list-plans` 以 JSON 格式输出 |
| `--accounts` | str | `./accounts.csv` | 账号 CSV 文件路径 |
| `--rounds` | int | `1` | 总执行轮次，总用户数 = rounds × concurrency |
| `--concurrency` | int | `1` | 每批次并发虚拟用户数 |
| `--ramp-up` | float | `0` | 斜坡启动间隔秒数 |
| `--report-dir` | str | `./reports` | 报告输出目录 |
| `--success-threshold` | float | `95` | 成功率阈值 (0-100) |
| `--log-level` | str | `INFO` | 日志级别：`DEBUG` / `INFO` / `WARNING` |
| `--env key=value` | str | — | 覆盖 globals 值（可重复使用） |
| `--env-overrides` | str | — | JSON 格式环境覆盖（CI 传入） |

### 用法示例

```bash
# 单计划运行（默认取第一个）
python runner.py

# 指定命名计划
python runner.py --plan-name full_flow

# 100 轮每轮 5 用户并发（共 500 用户）
python runner.py --rounds 100 --concurrency 5

# 覆盖 base_url（切换环境）
python runner.py --env base_url=https://staging.api.com

# 多个 env 覆盖
python runner.py --env base_url=https://dev.api.com --env timeout=60

# 完整参数
python runner.py \
  --plan examples/plan.yaml \
  --plan-name smoke_test \
  --accounts examples/accounts.csv \
  --rounds 10 \
  --concurrency 5 \
  --ramp-up 2 \
  --report-dir ./reports \
  --success-threshold 95 \
  --log-level DEBUG
```

---

## 配置文件指南

配置文件采用 YAML 格式，包含以下顶级字段：

| 顶级字段 | 必需 | 说明 |
|---|---|---|
| `globals` | ✅ | 全局配置，所有键值自动注入用户变量池 |
| `interfaces` | ✅ | 接口定义列表 |
| `test_plan` | 二选一 | 单个测试计划的步骤列表（数组） |
| `test_plans` | 二选一 | 多个命名测试计划（字典，key=计划名，value=步骤列表） |
| `encrypt_methods` | — | 加密/解密方法注册表 |
| `custom_assertions` | — | 自定义断言注册表 |

### globals 全局配置

`globals` 中的所有键值对自动注入到每个虚拟用户的变量池中，可通过 `{{key}}` 在 URL、headers、body 中引用。

| 键 | 类型 | 默认值 | 说明 |
|---|---|---|---|
| `base_url` | string | — | 默认 API 基础 URL |
| `base_urls` | dict | — | 命名域名映射，接口可通过 `{{base_urls.xxx}}` 引用 |
| `timeout` | int | — | HTTP 请求超时秒数 |
| `user_timeout` | int | — | 单用户计划超时秒数，超时后强制终止 |
| `default_content_type` | string | `application/json` | 未显式设置 Content-Type 时的默认序列化方式 |
| `max_response_size` | int | `10485760` (10MB) | 响应体最大字节数，超出截断。`0`=不限制 |
| `verify_ssl` | bool | 环境变量 `PYTHONHTTPSVERIFY` | 是否验证 SSL 证书，配置文件优先于环境变量 |
| `user_agent` | string | `auto-test-framework/1.0` | 自定义 User-Agent 请求头 |
| `cookie_auto_inject` | bool | `false` | 是否自动将提取的 Cookie 注入后续请求 |
| `verbose_request_log` | bool | `false` | 是否生成逐请求详细日志 `requests_{plan_name}.log` |
| `html_parser` | string | `html.parser` | HTML 解析器，可选 `lxml`（需安装） |
| `sensitive_fields` | list | 不脱敏 | 报告脱敏字段列表，支持通配符 `*token*` |
| `request_id` | string | uuid4 | 请求追踪标识（`X-Request-Id` 头），可自定义前缀 |

```yaml
globals:
  base_url: "https://api.example.com"
  base_urls:
    payment: "https://payment.api.com"
    auth: "https://auth.api.com"
  timeout: 30
  user_timeout: 300
  default_content_type: "application/json"
  max_response_size: 10485760
  verify_ssl: true
  cookie_auto_inject: false
  verbose_request_log: false
  html_parser: "html.parser"
  sensitive_fields:
    - "password"
    - "token"
    - "*token*"
  request_id: "test-2026-"
```

### interfaces 接口定义

每个接口包含以下字段：

| 字段 | 类型 | 必需 | 说明 |
|---|---|---|---|
| `name` | string | ✅ | 接口唯一标识，供 `test_plan` 步骤引用 |
| `method` | string | ✅ | `GET` / `POST` / `PUT` / `DELETE` / `PATCH` |
| `url` | string | ✅ | URL 模板，支持 `{{变量}}` 占位符 |
| `base_url` | string | — | 接口级域名覆盖（优先级：步骤 > 接口 > globals.base_url） |
| `headers` | dict | — | 请求头键值对，支持变量 |
| `body` | dict/str | — | 请求体，序列化方式由 Content-Type 决定 |
| `extract` | list | — | 响应提取规则 |
| `asserts` | list | — | 断言规则列表 |
| `is_login` | bool | — | 标记为登录接口（每个用户仅执行一次） |
| `login_retry` | int | — | 登录专属重试次数，仅 `is_login: true` 时生效 |
| `timeout` | int | — | 接口级 HTTP 超时覆盖（优先级 > globals.timeout） |
| `encrypt_fields` | list | — | 字段级请求加密规则 |
| `encrypt_body` | dict | — | 请求整体加密配置 `{enabled: true, method: "xxx"}` |
| `decrypt_response` | dict | — | 响应解密配置 |

```yaml
interfaces:
  - name: login
    method: POST
    url: "{{base_url}}/login"
    headers:
      Content-Type: "application/json"
    body:
      username: "{{username}}"
      password: "{{password}}"
    extract:
      - name: token
        type: jsonpath
        expression: "$.data.token"
    asserts:
      - type: status_code
        expected: 200
    is_login: true
    login_retry: 2
```

### 测试计划 test_plan / test_plans

**单计划模式**（`test_plan`）：一个 YAML 文件定义一个测试计划。

```yaml
test_plan:
  - id: step_login
    interface: login
  - id: step_query
    interface: get_data
```

**多命名计划模式**（`test_plans`）：一个 YAML 文件包含多个计划，共享 interfaces。

```yaml
test_plans:
  smoke_test:           # key = 计划名，--plan-name 引用
    - id: step_login
      interface: login
    - id: step_query
      interface: get_data

  full_flow:            # 另一个计划，含更多步骤
    - id: step_login
      interface: login
    - id: step_create
      interface: create_order
    - id: step_update
      interface: update_order
```

> `test_plan` 与 `test_plans` 互斥，同时存在时报错。

### 步骤配置

每个步骤包含以下字段：

| 字段 | 说明 |
|---|---|
| `id` | 步骤唯一标识，供其他步骤引用 |
| `interface` | 引用 `interfaces` 中定义的接口名称 |
| `repeat` | 该步骤重复执行的次数（每次独立解析变量） |
| `delay_between_repeats` | 每次重复间隔秒数 |
| `retry` | 失败重试次数（不含首次） |
| `retry_delay` | 重试间隔秒数（默认 1） |
| `retry_on_auth_failure` | 收到 401 时是否自动重登并重试 |
| `failure_handling` | 失败行为：`stop`（终止用户）/ `continue`（继续下一步） |
| `params` | 向当前步骤注入变量（覆盖同名变量） |
| `headers` | 深度合并到接口定义 headers |
| `body` | 深度合并到接口定义 body |
| `asserts` | 完全覆盖接口定义的 asserts |
| `asserts_append` | 追加到接口定义的 asserts 后面 |
| `encrypt_fields` | 步骤级加密覆盖（替换接口定义） |
| `base_url` | 步骤级域名覆盖（最高优先级） |

```yaml
- id: step_get_orders
  interface: get_order_list
  repeat: 3
  delay_between_repeats: 0.5
  retry: 2
  retry_delay: 1
  failure_handling: continue
  params:
    token: "{{step_login.token}}"
  headers:
    X-Custom: "value"
  asserts_append:
    - type: response_time
      max_ms: 500
```

### 变量系统

#### 占位符语法

| 语法 | 说明 | 示例 |
|---|---|---|
| `{{var_name}}` | 从上下文查找（params → user变量池 → globals） | `{{token}}` |
| `{{step_id.var_name}}` | 引用指定步骤提取的变量 | `{{step_login.token}}` |
| `{{step_id.var_name\|random}}` | 列表随机取值 | `{{step_get.orderIds\|random}}` |
| `{{dict_key.sub_key}}` | dict 子键引用（非 `step_` 前缀） | `{{base_urls.payment}}` |

#### 查找优先级

```
步骤 params 注入 → 用户变量池 (is_login + CSV + globals) → 步骤级变量 (仅 step_id.var 引用)
```

#### 内置函数

| 函数 | 说明 | 示例输出 |
|---|---|---|
| `{{$now.TIMESTAMP}}` | Unix 毫秒时间戳 | `1718096400000` |
| `{{$now.DATE}}` | 当前日期 | `2026-06-12` |
| `{{$now.DATETIME}}` | 当前日期时间 | `2026-06-12_21-00-00` |
| `{{$random.hex(16)}}` | 随机 hex（默认 8 位） | `a1b2c3d4e5f67890` |
| `{{$random.digits(6)}}` | 随机数字 | `839201` |
| `{{$random.string(8)}}` | 随机字母数字 | `Kj9xPqLm` |
| `{{$sequence.order}}` | 全局递增序号（跨用户共享） | `1, 2, 3...` |

```yaml
body:
  orderNo: "ORD-{{$now.TIMESTAMP}}-{{$random.digits(4)}}"
  serialNo: "{{$sequence.order}}"
```

### 响应提取 extract

每条提取规则使用统一 Schema：

```yaml
extract:
  - name: <变量名>       # string，必需
    type: <提取方式>      # string，必需
    expression: <表达式>  # string，除 status_code 外均必需
    group: <捕获组>       # int，可选，仅 regex，默认 1
    attribute: <属性名>   # string，可选，仅 html，默认 "text"
    multiple: <是否多选>  # bool，可选，仅 html，默认 false
```

| type | expression 含义 | 示例 expression |
|---|---|---|
| `jsonpath` | JSONPath 表达式 | `$.data.token` |
| `regex` | 正则表达式（含捕获组） | `csrf=(\\w+)` |
| `header` | 响应头字段名 | `X-Trace-Id` |
| `status_code` | 无需 expression | — |
| `cookie` | Cookie 名称 | `JSESSIONID` |
| `html` | CSS 选择器 | `input[name=_csrf]` |

```yaml
extract:
  - name: token
    type: jsonpath
    expression: "$.data.token"
  - name: csrf
    type: html
    selector: "input[name=_csrf]"
    attribute: "value"
  - name: page_title
    type: html
    selector: "h1"
    attribute: "text"
  - name: product_names
    type: html
    selector: "div.product span.name"
    attribute: "text"
    multiple: true
```

### 断言系统

#### 内置断言（7 种）

| type | 字段 | 示例 |
|---|---|---|
| `status_code` | `expected` | `{type: status_code, expected: 200}` |
| `jsonpath` | `expression`, `expected` | `{type: jsonpath, expression: "$.code", expected: 0}` |
| `contains` | `expected` | `{type: contains, expected: "success"}` |
| `header` | `name`, `expected` | `{type: header, name: "Content-Type", expected: "application/json"}` |
| `script` | `script` | `{type: script, script: "len(response.json()['data']) > 0"}` |
| `response_time` | `max_ms` | `{type: response_time, max_ms: 5000}` |
| `json_schema` | `schema` | `{type: json_schema, schema: "./schemas/order.json"}` |

#### 自定义断言 custom_assertions

```yaml
custom_assertions:
  - name: business_code_ok
    description: "业务返回码为 0"
    type: jsonpath
    expression: "$.code"
    operator: equals
    expected: 0
  - name: data_not_empty
    description: "data 非空"
    type: jsonpath
    expression: "$.data"
    operator: not_null

interfaces:
  - name: get_orders
    asserts:
      - type: status_code
        expected: 200
      - ref: business_code_ok     # 引用自定义断言
      - ref: data_not_empty
```

#### 操作符（11 种，用于自定义断言）

`equals` / `not_null` / `is_empty` / `gt` / `lt` / `gte` / `lte` / `in_list` / `contains` / `regex` / `length_gt`

#### 否定断言

```yaml
{ref: data_not_empty, negate: true}   # data 必须为空
```

### 加密/解密

#### encrypt_methods 注册表

| type | 说明 | 依赖 |
|---|---|---|
| `rsa` | RSA 非对称加密，需 `public_key`/`private_key` 文件路径 | `cryptography` |
| `aes` | AES 对称加密，支持 `key`（`${ENV}` 注入）、`mode`（ecb/cbc） | `cryptography` |
| `hash` | 哈希摘要，支持 `algorithm`（md5/sha256/sha512） | `hashlib`（标准库） |
| `custom` | 自定义 Python 模块，需 `module` + `func` | 用户提供 |

```yaml
encrypt_methods:
  rsa_login:
    type: rsa
    public_key: "./keys/public.pem"
    encoding: base64   # base64 / hex
  aes_body:
    type: aes
    key: "${AES_KEY}"
    mode: ecb
    encoding: base64
  sign_md5:
    type: hash
    algorithm: md5
    encoding: hex
```

#### 使用方式

```yaml
interfaces:
  - name: login
    body:
      username: "{{username}}"
      password: "{{password}}"
    # 字段级加密
    encrypt_fields:
      - field: "password"
        method: "rsa_login"
    # 整体加密
    encrypt_body:
      enabled: true
      method: "aes_body"
    # 响应解密（整体）
    decrypt_response:
      enabled: true
      method: "aes_body"
    # 响应解密（字段级 + 注入变量池）
    decrypt_response:
      fields:
        - field: "data.payload"
          method: "aes_body"
          extract_to: "decrypted"
```

### 账号文件 CSV

至少包含 `username`、`password` 两列，其他列自动注入用户变量池。

```csv
username,password,role
alice@example.com,pass123,admin
bob@example.com,pass456,user
charlie@example.com,pass789,user
```

`role` 列值自动注入，可在接口中通过 `{{role}}` 引用。

---

## test_suites.yaml

供 CI/CD（Jenkinsfile）动态加载的测试套件注册表：

| 字段 | 类型 | 说明 |
|---|---|---|
| `name` | string | 套件名称，CI 界面展示 |
| `description` | string | 套件描述 |
| `plan_file` | string | 测试计划 YAML 文件路径 |
| `plan_name` | string | 当 plan_file 使用 test_plans 模式时，指定要执行的计划 |
| `accounts_file` | string | 账号 CSV 文件路径 |
| `rounds` | int | 总执行轮次 |
| `concurrency` | int | 每批次并发数 |
| `success_threshold` | int | 成功率阈值 |
| `enabled` | bool | 是否启用（false 时 CI 默认不展示） |
| `tags` | list | 分类标签 |
| `env_overrides` | dict | 覆盖 globals 值（整体替换） |

```yaml
test_suites:
  - name: "smoke"
    description: "冒烟测试 — DEV 环境快速验证"
    plan_file: "./examples/plan.yaml"
    plan_name: "smoke_test"
    accounts_file: "./examples/accounts.csv"
    rounds: 1
    concurrency: 1
    success_threshold: 95
    enabled: true
    tags: ["smoke", "quick", "dev"]
    env_overrides:
      base_url: "https://dev-api.example.com"

  - name: "regression"
    description: "全量回归 — PROD 10并发 × 100轮"
    plan_file: "./examples/plan.yaml"
    plan_name: "full_flow"
    accounts_file: "./examples/accounts.csv"
    rounds: 100
    concurrency: 10
    success_threshold: 95
    enabled: true
    tags: ["regression", "full", "prod"]
```

---

## 完整配置示例

```yaml
# plan.yaml — 完整配置参考
globals:
  base_url: "https://api.example.com"
  timeout: 30
  user_timeout: 300
  default_content_type: "application/json"
  max_response_size: 10485760
  verify_ssl: true
  cookie_auto_inject: false
  verbose_request_log: true
  sensitive_fields:
    - "password"
    - "token"
    - "*token*"

encrypt_methods:
  rsa_login:
    type: rsa
    public_key: "./keys/public.pem"
    encoding: base64

custom_assertions:
  - name: business_code_ok
    type: jsonpath
    expression: "$.code"
    operator: equals
    expected: 0

interfaces:
  - name: login
    method: POST
    url: "{{base_url}}/login"
    headers:
      Content-Type: "application/json"
    body:
      username: "{{username}}"
      password: "{{password}}"
    extract:
      - name: token
        type: jsonpath
        expression: "$.data.token"
    asserts:
      - type: status_code
        expected: 200
      - ref: business_code_ok
    is_login: true
    login_retry: 2
    encrypt_fields:
      - field: "password"
        method: "rsa_login"

  - name: get_orders
    method: GET
    url: "{{base_url}}/orders?page=1"
    headers:
      Authorization: "Bearer {{token}}"
    extract:
      - name: orderIds
        type: jsonpath
        expression: "$.data.orders[*].id"
    asserts:
      - type: status_code
        expected: 200

test_plans:
  smoke_test:
    - id: step_login
      interface: login
      repeat: 1
      failure_handling: stop
      retry: 1
    - id: step_get_orders
      interface: get_orders
      repeat: 1
      params:
        token: "{{step_login.token}}"
```

---

## 目录结构

```
├── runner.py              # CLI 入口
├── config_loader.py       # 配置加载 + 编译期校验
├── executor.py            # 批次调度引擎
├── account_pool.py        # 账号池管理器
├── user_runner.py         # 单用户执行器
├── http_client.py         # httpx HTTP 封装
├── variable_resolver.py   # 变量解析引擎
├── extractor.py           # 响应提取器
├── assertor.py            # 断言引擎
├── encryptor.py           # 加密/解密引擎
├── reporter.py            # JSON 报告生成
├── html_reporter.py       # HTML 报告渲染
├── logger.py              # 日志配置
├── exceptions.py          # 自定义异常
├── Jenkinsfile            # CI Pipeline
├── test_suites.yaml       # 测试套件注册表
├── requirements.txt       # Python 依赖
├── examples/              # 示例配置
├── plans/                 # 场景计划
├── accounts/              # 账号文件
├── schemas/               # JSON Schema
└── templates/             # Jinja2 模板
```

---

## 技术栈

| 组件 | 选型 | 说明 |
|---|---|---|
| 语言 | Python 3.10+ | — |
| HTTP 客户端 | `httpx` | 异步、HTTP/2 |
| 配置解析 | `pyyaml` | YAML 加载 |
| 报告模板 | `jinja2` | HTML 渲染 |
| JSONPath | `jsonpath-ng` | JSON 提取 |
| 重试 | `tenacity` | 失败重试 |
| 加密 | `cryptography` | RSA / AES |
| HTML 解析 | `beautifulsoup4` | CSS 选择器提取 |
