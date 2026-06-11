## 1. 项目骨架与基础模块

- [x] 1.1 创建项目目录结构（`plans/`、`accounts/`、`schemas/`、`templates/`、`examples/`）
- [x] 1.2 编写 `requirements.txt`（`httpx`、`pyyaml`、`jinja2`、`jsonpath-ng`、`tenacity`）
- [x] 1.3 编写 `setup_venv.ps1`（Windows 虚拟环境初始化脚本）
- [x] 1.4 编写 `setup_venv.sh`（Linux 虚拟环境初始化脚本）
- [x] 1.5 编写 `.gitignore`（忽略 `.venv/`、`reports/`、`__pycache__/`、`*.pyc`）
- [x] 1.6 编写 `exceptions.py`（自定义异常类：`ConfigError`、`StepFailureError`、`AuthFailureError`、`TimeoutError`、`CircularDependencyError`）
- [x] 1.7 编写 `logger.py`（logging 配置：INFO 控制台 + DEBUG 文件，支持 `--log-level` 覆盖）

## 2. 配置加载与校验

- [x] 2.1 编写 `config_loader.py`：加载 YAML 文件，解析 `globals`、`interfaces`、`custom_assertions`
- [x] 2.2 支持 `test_plan`（单列表）和 `test_plans`（多命名字典）两种模式，冲突时报错
- [x] 2.3 实现 `--plan-name` 选择和 `--list-plans` / `--list-plans --json` 计划列表功能
- [x] 2.4 实现启动编译期校验：接口引用存在性检查（遍历步骤 `interface` → 在 `interfaces` 中查找）
- [x] 2.5 实现启动编译期校验：循环依赖检测（将步骤 + 依赖建图 → Kahn 拓扑排序 → 环检测并输出路径）
- [x] 2.6 实现环境覆盖：`--env key=value` CLI 参数、`--env-overrides '{"key":"val"}'` JSON 参数、`test_suites.yaml` 的 `env_overrides` 字段，优先级 CLIs > env_overrides > globals 文件值
- [x] 2.7 实现 `globals` 全局配置注入用户变量池（`base_url`、`timeout`、`user_timeout`、`default_content_type`、`max_response_size`、`verify_ssl`、`user_agent`、`cookie_auto_inject`、`verbose_request_log`、`sensitive_fields`、`request_id`）

## 3. HTTP 客户端

- [x] 3.1 编写 `http_client.py`：基于 `httpx.AsyncClient` 封装异步 HTTP 请求
- [x] 3.2 支持自动注入 `User-Agent`（默认 `auto-test-framework/<version>`，可配置覆盖）
- [x] 3.3 支持自动注入 `X-Request-Id`（默认 `uuid4`，可配置前缀）
- [x] 3.4 支持 `max_response_size` 截断（默认 10 MB，超出记录警告）
- [x] 3.5 支持 `verify_ssl`（默认读 `PYTHONHTTPSVERIFY` 环境变量，配置文件显式指定则覆盖）
- [x] 3.6 支持 `timeout`（全局级 + 接口级覆盖，优先级：接口 > globals）
- [x] 3.7 支持 Cookie 自动注入（`cookie_auto_inject: true` 时，自动将已提取 Cookie 写入 jar）

## 4. 变量解析引擎

- [x] 4.1 编写 `variable_resolver.py`：解析 `{{var_name}}` / `{{step_id.var_name}}` / `{{step_id.var_name|random}}` 三种语法
- [x] 4.2 实现无前缀 `{{var_name}}` 上下文查找链：步骤 `params` → 用户变量池（is_login 提升 + CSV 注入 + globals 注入）
- [x] 4.3 实现带前缀 `{{step_id.var_name}}` 直接查找指定步骤提取的变量
- [x] 4.4 实现 `|random` 修饰符：列表随机选一项，空列表报错停止用户
- [x] 4.5 实现内置函数：`$now`（`TIMESTAMP`/`DATE`/`DATETIME`）、`$random`（`hex(N)`/`digits(N)`/`string(N)`）、`$sequence`（`<name>` 全局递增）
- [x] 4.6 每次 `repeat` 独立执行一次变量解析（`|random` 和内置函数每次生成新值）
- [x] 4.7 retry 重试时重新解析所有变量

## 5. 响应提取器

- [x] 5.1 编写 `extractor.py`：统一 extract Schema（`name` + `type` + `expression` [+ `group`]）
- [x] 5.2 实现 `type: jsonpath`（`jsonpath-ng` 解析 JSON 响应体，支持数组结果保持 list 类型）
- [x] 5.3 实现 `type: regex`（正则匹配响应体文本，`group` 默认 1）
- [x] 5.4 实现 `type: header`（从响应头提取指定名称的值）
- [x] 5.5 实现 `type: status_code`（提取 HTTP 状态码）
- [x] 5.6 实现 `type: cookie`（从 `Set-Cookie` 响应头提取指定名称的 Cookie 值）

## 6. 断言引擎

- [x] 6.1 编写 `assertor.py`：断言执行器，按顺序执行 `asserts` 列表，任意失败则整体失败
- [x] 6.2 实现 7 种内置断言：`status_code`、`jsonpath`、`contains`、`header`、`script`（纯表达式，无 import）、`response_time`（`max_ms`）、`json_schema`（引用外部文件）
- [x] 6.3 实现 `custom_assertions` 注册表：YAML 顶级字段定义 → `ref: <name>` 引用，支持参数覆盖（`expected` 等）
- [x] 6.4 实现 11 种操作符：`equals`、`not_null`、`is_empty`、`gt`、`lt`、`gte`、`lte`、`in_list`、`contains`、`regex`、`length_gt`
- [x] 6.5 实现 `negate: true` 否定断言反转
- [x] 6.6 实现步骤级 `asserts`（完全覆盖接口定义）和 `asserts_append`（追加到接口断言后）

## 7. 账号池管理

- [x] 7.1 编写 `account_pool.py`：CSV 账号加载（`csv.DictReader`），至少 `username`/`password` 列，自定义列自动注入变量池
- [x] 7.2 实现四态状态机：`idle` → `allocated`（`acquire(n)`）→ `active`（`mark_logged_in()` 注入 session）→ 批次结束 `recycle_all_active()` 转 `idle`（清 session）；登录失败 → `discarded`
- [x] 7.3 实现 `asyncio.Lock` 保护 `acquire`/`recycle`/`discard` 操作
- [x] 7.4 实现 session 管理：登录成功注入 token/Cookie/提取变量；步骤执行期间全程保持；批次结束统一清空
- [x] 7.5 实现账号丢弃逻辑：登录 `login_retry` 耗尽后永久移除，记录丢弃原因

## 8. 单用户执行器

- [x] 8.1 编写 `user_runner.py`：单用户顺序执行 `test_plan` 步骤，协调变量解析 → HTTP 请求 → 响应提取 → 断言
- [x] 8.2 实现 `repeat` 循环（每次 repeat 独立变量解析 + 独立 `retry` 额度）和 `delay_between_repeats` 间隔等待
- [x] 8.3 实现 401 自动重登：用原账号密码重新调用登录接口（专用 1 次，不计 `retry`），成功后重试原步骤
- [x] 8.4 实现重试逻辑：固定延迟 `retry_delay`（默认 1s）；401 重登失败后走普通 `retry`；`login_retry` 独立于步骤 `retry`
- [x] 8.5 实现 `failure_handling: stop`（重试耗尽后立即终止用户，账号保持 active）和 `continue`（继续下一步）
- [x] 8.6 实现 `user_timeout` 超时控制（超时后强制终止该用户并标记失败）
- [x] 8.7 实现步骤级 `headers`/`body` 深度合并逻辑（同名覆盖，不同保留）
- [x] 8.8 实现 is_login 提取变量自动提升到用户变量池

## 9. 批次调度引擎

- [x] 9.1 编写 `executor.py`：批次调度器，`N = min(concurrency, pool.available_count, remaining_rounds)` 拆分批次
- [x] 9.2 实现 `asyncio.gather` 启动 N 个协程并行执行，等待全部完成
- [x] 9.3 实现斜坡启动：`asyncio.sleep(--ramp-up)` 间隔启动协程
- [x] 9.4 实现批次结束流程：收集结果 → `account_pool.recycle_all_active()`（清 session 转 idle）→ 进入下一批次
- [x] 9.5 实现优雅退出：注册 `SIGTERM`/`SIGINT` 信号 → 暂停 `user_timeout` → 等当前批次完成 → 回收 → 生成部分报告（标注 `interrupted`）
- [x] 9.6 实现池耗尽处理：`available_count < rounds` 时打印警告，按可用数执行

## 10. 报告生成

- [x] 10.1 编写 `reporter.py`：数据收集编排 → 生成 `report.json`（按 Section 11 JSON Schema）
- [x] 10.2 编写 `html_reporter.py`：Jinja2 渲染 → 输出完整独立 HTML（内嵌 CSS/JS/数据）
- [x] 10.3 实现敏感字段脱敏（`sensitive_fields` 通配符匹配 → `***`）
- [x] 10.4 实现报告文件命名：`report_{plan_name}_{timestamp}.html|.json`，时间戳格式 `yyyy-MM-dd_HH-mm-ss`
- [x] 10.5 实现 `verbose_request_log` 详细日志：`requests_{plan_name}.log` 含每轮每个用户每次请求的完整入参和响应
- [x] 10.6 实现性能指标统计（`avg`/`min`/`max`/`p50`/`p90`/`p99`），仅统计每次 repeat 的首次成功调用，排除 retry/重登

## 11. HTML 报告模板

- [x] 11.1 编写 `templates/report_template.html`：Jinja2 模板，响应式布局
- [x] 11.2 实现 11 个模块：报告头部、Dashboard 仪表盘、测试结论、执行时间线甘特图、用户详情列表（可展开）、接口级聚合统计、失败详情汇总、依赖链分析、账号使用统计、环境信息、附件导出
- [x] 11.3 实现配色方案：通过绿 `#27ae60` / 失败红 `#e74c3c` / 警告橙 `#f39c12` / 信息蓝 `#3498db`
- [x] 11.4 实现交互功能：表格排序（点击列头）、关键词搜索/过滤、折叠/展开详情、一键复制 JSON
- [x] 11.5 实现 Chart.js 图表：饼图（错误分布）、柱状图（接口响应时间）、折线图（批次成功率趋势）
- [x] 11.6 实现打印友好 CSS（`@media print`）

## 12. CLI 入口

- [x] 12.1 编写 `runner.py`：`argparse` 命令行入口，组装全部模块
- [x] 12.2 实现全部 CLI 参数：`--plan`、`--plan-name`、`--list-plans`、`--list-plans --json`、`--accounts`、`--rounds`、`--concurrency`、`--report-dir`、`--success-threshold`、`--log-level`、`--ramp-up`、`--env`、`--env-overrides`
- [x] 12.3 实现退出码：成功率 ≥ 阈值 → 0，否则 → 1

## 13. CI/CD 集成

- [x] 13.1 编写 `Jenkinsfile`：6 阶段 Pipeline（Checkout → Resolve Plans → Setup → Run Tests → Aggregate Report → Post）
- [x] 13.2 实现参数化构建：`TEST_PLANS`、`PLAN_NAME`、`CONCURRENCY`、`ROUNDS`、`SUCCESS_THRESHOLD`、`LOG_LEVEL`、`ACCOUNTS_FILE`、`REPORT_DIR`、`EXECUTION_MODE`
- [x] 13.3 实现 `test_suites.yaml` 解析与 `env_overrides` 注入到 CLI
- [x] 13.4 实现 Post 阶段：归档产物（`archiveArtifacts`）、发布 HTML（`publishHTML`）、清理工作区

## 14. 示例文件与文档

- [x] 14.1 编写 `examples/plan.yaml`（完整示例：globals + interfaces + test_plans + custom_assertions）
- [x] 14.2 编写 `examples/accounts.csv`（示例账号文件）
- [x] 14.3 编写 `plans/order_flow.yaml`、`plans/user_flow.yaml`、`plans/stress_plan.yaml` 示例计划
- [x] 14.4 编写 `accounts/order_accounts.csv`、`accounts/user_accounts.csv`、`accounts/stress_accounts.csv`
- [x] 14.5 编写 `test_suites.yaml`（完整套件注册示例）
- [x] 14.6 编写 `schemas/order_response.json`（JSON Schema 示例）
- [x] 14.7 编写 `README.md`（项目说明文档）

## 15. 加密/解密引擎

- [x] 15.1 编写 `encryptor.py`：加密方法注册表（`EncryptMethod` dataclass + `EncryptorRegistry`）
- [x] 15.2 实现内置 RSA 加密（`cryptography` 库，支持 PKCS1v15/OAEP padding，公钥文件加载）
- [x] 15.3 实现内置 AES 加密（`cryptography` 库，支持 ECB/CBC 模式，key 支持 `${ENV}` 环境变量注入）
- [x] 15.4 实现内置 Hash 摘要（`hashlib` 标准库，支持 md5/sha256/sha512，base64/hex 编码）
- [x] 15.5 实现 `encrypt_fields()`：字段级请求加密（支持 `a.b.c` 嵌套路径，依次执行多条规则）
- [x] 15.6 实现 `encrypt_body()`：请求整体加密
- [x] 15.7 实现 `decrypt_body()`：整体响应解密（在 `HTTPResponse` 构建前执行）
- [x] 15.8 实现 `decrypt_fields()`：字段级响应解密（解密后注入变量池 `extract_to`）
- [x] 15.9 实现 `type: custom` 自定义加密模块动态导入（`importlib.import_module`）
- [x] 15.10 集成到 `http_client.py`：请求整体加密 + 响应整体解密 hook 点
- [x] 15.11 集成到 `user_runner.py`：字段级加密/解密 hook 点
- [x] 15.12 集成到 `config_loader.py`：解析 `encrypt_methods` 顶级字段，步骤级覆盖校验
- [x] 15.13 更新 `requirements.txt`：添加 `cryptography` 依赖

## 16. base_url 多域名支持

- [x] 16.1 扩展 `variable_resolver.py`：支持 `{{dict_key.sub_key}}` 模式（非 `step_` 前缀时从 `user_variables[dict_key][sub_key]` 取值）
- [x] 16.2 更新 `config_loader.py`：解析 `globals.base_urls` dict 结构
- [x] 16.3 实现接口级 `base_url` 字段（覆盖 globals.base_url）
- [x] 16.4 实现步骤级 `base_url` 字段（覆盖接口级 base_url）
- [x] 16.5 实现 `{{base_url}}` 解析优先级：步骤 > 接口 > globals.base_url > globals.base_urls.default
- [x] 16.6 更新 `apply_env_overrides`：`env_overrides.base_urls` 整体替换（非深度合并）

## 17. HTML 标签提取

- [x] 17.1 更新 `requirements.txt`：添加 `beautifulsoup4`、注释 `lxml`（可选加速）
- [x] 17.2 扩展 `extractor.py`：新增 `_extract_html()` 函数（BeautifulSoup + CSS 选择器）
- [x] 17.3 支持 `attribute` 参数（提取 HTML 属性如 `value`/`href`/`content`，默认 `text`）
- [x] 17.4 支持 `multiple: true` 多元素提取（返回列表，可配合 `|random`）
- [x] 17.5 支持 `globals.html_parser` 配置（默认 `html.parser`，可切换 `lxml`）
