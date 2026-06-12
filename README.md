# API 自动化测试框架

轻量级、YAML 驱动、CLI 入口、支持 CI 集成的 Python 接口自动化测试框架。

## 特性

- **纯 YAML 配置**：接口定义、测试计划、断言规则全部 YAML 化，无需编码
- **多命名计划**：一个文件可包含多个测试计划，共享接口定义
- **账号池管理**：CSV 加载 → 独占分配 → 批次结束统一回收
- **asyncio 并发**：单机支持 ≥200 虚拟用户并行执行
- **变量解析引擎**：`{{}}` 占位符、`|random` 修饰符、内置函数 `$now/$random/$sequence`
- **多域名支持**：`globals.base_urls` 命名 URL 映射 + `{{base_urls.xxx}}` 引用
- **7 种内置断言** + `custom_assertions` 自定义注册
- **自动重登**：401 响应自动用原账号重登
- **加密/解密引擎**：RSA/AES/Hash 内置 + custom 自定义，请求加密 + 响应解密
- **HTML 标签提取**：CSS 选择器从网页提取 CSRF token 等数据
- **双格式报告**：HTML（卡片布局）+ JSON（完整 Schema）
- **CI/CD 集成**：Jenkinsfile + test_suites.yaml 多计划动态选择

## 快速开始

```bash
# 1. 初始化虚拟环境
# Windows:
.\setup_venv.ps1
# Linux:
bash setup_venv.sh

# 2. 激活虚拟环境
# Windows: .venv\Scripts\Activate.ps1
# Linux:   source .venv/bin/activate

# 3. 运行测试
python runner.py

# 4. 列出可用计划
python runner.py --list-plans
python runner.py --list-plans --json
```

### 常用运行示例

```bash
# 指定命名计划
python runner.py --plan-name full_flow

# 多域名环境
python runner.py --env base_url=https://staging.api.com

# 高并发压测
python runner.py --rounds 100 --concurrency 10 --ramp-up 2

# 完整参数
python runner.py \
  --plan examples/plan.yaml \
  --plan-name smoke_test \
  --accounts examples/accounts.csv \
  --rounds 10 \
  --concurrency 5 \
  --report-dir ./reports \
  --success-threshold 95 \
  --log-level DEBUG
```

## CLI 参数

| 参数 | 默认值 | 说明 |
|---|---|---|
| `--plan` | `./plan.yaml` | 测试计划 YAML 文件路径 |
| `--plan-name` | 第一个计划 | 指定 `test_plans` 中的命名计划 |
| `--list-plans` | — | 列出所有可用计划（配合 `--json` JSON输出） |
| `--accounts` | `./accounts.csv` | 账号 CSV 文件路径 |
| `--rounds` | `1` | 总执行轮次（总用户数 = rounds × concurrency） |
| `--concurrency` | `1` | 每批次并发虚拟用户数 |
| `--ramp-up` | `0` | 斜坡启动间隔秒数 |
| `--report-dir` | `./reports` | 报告输出目录 |
| `--success-threshold` | `95` | 成功率阈值 (0-100) |
| `--log-level` | `INFO` | 日志级别：`DEBUG` / `INFO` / `WARNING` |
| `--env key=value` | — | 覆盖 globals 值（可重复使用） |
| `--env-overrides` | — | JSON 格式环境覆盖（CI 传入） |

## 配置能力

### 加密/解密

```yaml
encrypt_methods:
  rsa_login:
    type: rsa
    public_key: "./keys/public.pem"

interfaces:
  - name: login
    encrypt_fields:
      - field: "password"
        method: "rsa_login"
    decrypt_response:
      enabled: true
      method: "aes_body"
```

### 多域名

```yaml
globals:
  base_urls:
    payment: "https://payment.api.com"
    auth: "https://auth.api.com"

interfaces:
  - name: login
    url: "{{base_urls.auth}}/login"
```

### HTML 提取

```yaml
extract:
  - name: csrf_token
    type: html
    selector: "input[name=_csrf]"
    attribute: "value"
```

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

## 技术栈

| 组件 | 选型 | 说明 |
|---|---|---|
| 语言 | Python 3.10+ | — |
| HTTP | `httpx` | 异步、HTTP/2 |
| 配置 | `pyyaml` | YAML 解析 |
| 报告 | `jinja2` | HTML 模板渲染 |
| JSONPath | `jsonpath-ng` | JSON 值提取 |
| 重试 | `tenacity` | 失败重试 |
| 加密 | `cryptography` | RSA/AES |
| HTML | `beautifulsoup4` | CSS 选择器提取 |
