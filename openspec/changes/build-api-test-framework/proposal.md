## Why

现有业务涉及多个 API 接口，接口之间存在依赖关系（登录 token、订单 ID 等）。需要模拟多个真实用户并发执行业务流程，验证接口功能正确性与系统在多用户并发下的稳定性。当前缺乏一个轻量级、YAML 驱动、可 CI 集成的接口自动化测试工具，导致回归测试依赖手工或零散脚本，无法持续验证。

## What Changes

从零构建一个命令行驱动的 Python API 自动化测试框架（约 16 个模块），核心变更：

- 新增 YAML 配置体系：`globals` + `interfaces` + `test_plan`/`test_plans`，支持单/多命名计划
- 新增变量解析引擎：`{{step_id.var_name}}` / `|random` / 内置函数 `$now`/`$random`/`$sequence`
- 新增账号池管理：CSV 加载 → 分配 → 登录 → 执行 → 批次结束统一回收
- 新增 asyncio 并发批次执行：每批次 N 个虚拟用户并行，支持斜坡启动
- 新增断言引擎：7 种内置类型 + `custom_assertions` 注册引用机制
- 新增自动重登：401 响应触发独立重登 + 专用重试（不占用 retry 额度）
- 新增双格式报告：HTML（11 模块卡片布局）+ JSON（完整 Schema）
- 新增 CI/CD 集成：Jenkinsfile + test_suites.yaml 动态计划选择（多选 + 串行/并行）
- 新增启动编译期校验：接口存在性检查 + 循环依赖拓扑检测
- 新增优雅退出：Ctrl+C 等当前批次完成 → 生成部分报告 → 统一回收

## Capabilities

### New Capabilities

- `interface-config`: YAML/JSON 接口定义（method/url/headers/body/extract/asserts），测试计划步骤编排（顺序/重复/重试/失败策略），多命名计划共享接口定义
- `variable-resolution`: 响应变量提取（JSONPath/正则/Header/Cookie/状态码），`{{...}}` 占位符解析，作用域链查找（params → 用户变量池 → 步骤级变量），`|random` 随机取值，内置函数 `$now`/`$random`/`$sequence`
- `account-pool`: CSV 账号加载 → idle/allocated/active/discarded 四态状态机，批次内独占分配，批次结束统一清 session 回收，`asyncio.Lock` 线程安全
- `concurrent-execution`: 批次拆分（`N = min(concurrency, available, rounds)`），`asyncio` 协程并发，斜坡启动（`--ramp-up`），优雅退出（等当前批次 + 部分报告）
- `assertion-engine`: 7 种内置断言（status_code/jsonpath/contains/header/script/response_time/json_schema），`custom_assertions` 注册表 + `ref:` 引用，10 种操作符，`negate` 否定
- `auto-reauth`: 401 响应触发自动重登（原账号密码），专用重试 1 次不占 `retry` 额度，`login_retry` 独立于步骤 `retry`，登录失败直接丢弃账号
- `report-generation`: HTML 卡片式报告（仪表盘/结论/甘特图/用户详情/接口统计/失败汇总/依赖链/账号统计/环境信息），JSON 结构化报告（完整 Schema），敏感字段脱敏
- `ci-integration`: Jenkinsfile 6-stage Pipeline，`test_suites.yaml` 计划注册表 + `env_overrides` 环境切换，多选计划 + 串行/并行执行模式
- `encryption`: `encrypt_methods` 注册表（RSA/AES/Hash 内置 + custom 自定义），字段级/整体请求加密，整体/字段级响应解密，`cryptography` 依赖

### Modified Capabilities

无（从零构建，无需改造现有系统）

## Impact

- 新增约 16 个 Python 模块：`runner.py` / `config_loader.py` / `executor.py` / `account_pool.py` / `user_runner.py` / `http_client.py` / `variable_resolver.py` / `extractor.py` / `assertor.py` / `reporter.py` / `html_reporter.py` / `logger.py` / `exceptions.py`
- 新增配置文件：`Jenkinsfile` / `test_suites.yaml` / `requirements.txt` / `setup_venv.*` / `.gitignore`
- 新增示例文件：`examples/plan.yaml` / `examples/accounts.csv`
- 新增模板文件：`templates/report_template.html`
- 依赖库：`httpx`, `pyyaml`, `jinja2`, `jsonpath-ng`, `tenacity`
- 运行环境：Python 3.10+，venv 虚拟环境
- 无外部 API 依赖，无数据库依赖，无分布式组件
