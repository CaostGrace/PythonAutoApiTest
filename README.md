# API 自动化测试框架

轻量级、YAML 驱动、CLI 入口、支持 CI 集成的 Python 接口自动化测试框架。

## 特性

- **纯 YAML 配置**：接口定义、测试计划、断言规则全部 YAML 化，无需编码
- **多命名计划**：一个文件可包含多个测试计划，共享接口定义
- **账号池管理**：CSV 加载 → 独占分配 → 批次结束统一回收
- **asyncio 并发**：单机支持 ≥200 虚拟用户并行执行
- **变量解析引擎**：`{{...}}` 占位符、`|random` 修饰符、内置函数 `$now/$random/$sequence`
- **7 种内置断言** + `custom_assertions` 自定义注册
- **自动重登**：401 响应自动用原账号重登
- **双格式报告**：HTML（11 模块卡片）+ JSON（完整 Schema）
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

# 指定计划和参数
python runner.py \
  --plan examples/plan.yaml \
  --plan-name smoke_test \
  --accounts examples/accounts.csv \
  --rounds 10 \
  --concurrency 5
```

## 配置文件

| 文件 | 说明 |
|---|---|
| `plan.yaml` | 测试计划：globals + interfaces + test_plan/test_plans |
| `accounts.csv` | 账号池（至少 username, password 两列） |
| `test_suites.yaml` | CI 套件注册表（可选） |

## CLI 参数

| 参数 | 默认值 | 说明 |
|---|---|---|
| `--plan` | `./plan.yaml` | 测试计划 YAML |
| `--plan-name` | 第一个 | 命名计划选择 |
| `--list-plans` | — | 列出所有可用计划 |
| `--accounts` | `./accounts.csv` | 账号 CSV |
| `--rounds` | `1` | 总执行轮次 |
| `--concurrency` | `1` | 每批次并发数 |
| `--report-dir` | `./reports` | 报告输出目录 |
| `--success-threshold` | `95` | 成功率阈值 |
| `--ramp-up` | `0` | 斜坡启动间隔秒 |
| `--env key=value` | — | 覆盖 globals 值 |

## 目录结构

```
├── runner.py            # CLI 入口
├── config_loader.py     # 配置加载 + 编译期校验
├── executor.py          # 批次调度
├── account_pool.py      # 账号池管理
├── user_runner.py       # 单用户执行器
├── http_client.py       # httpx HTTP 封装
├── variable_resolver.py # 变量解析
├── extractor.py         # 响应提取
├── assertor.py          # 断言引擎
├── reporter.py          # JSON 报告
├── html_reporter.py     # HTML 报告
├── logger.py            # 日志配置
├── exceptions.py        # 自定义异常
├── examples/            # 示例配置
├── plans/               # 场景计划
├── accounts/            # 账号文件
├── schemas/             # JSON Schema
└── templates/           # Jinja2 模板
```

## 技术栈

Python 3.10+ · httpx · pyyaml · jinja2 · jsonpath-ng · tenacity
