## ADDED Requirements

### Requirement: Jenkinsfile Pipeline
系统 SHALL 提供 `Jenkinsfile`，支持 6 阶段流水线：Checkout → Resolve Plans → Setup → Run Tests → Aggregate Report → Post。支持参数化构建：`TEST_PLANS`（多选复选框）、`EXECUTION_MODE`（sequential/parallel）。

#### Scenario: 多选计划并行执行
- **WHEN** 用户在 Jenkins 界面勾选 `smoke_test` 和 `full_flow`，选择并行模式
- **THEN** 两个计划同时在不同 report 子目录执行，各自生成报告后聚合归档

### Requirement: test_suites.yaml 计划注册
系统 SHALL 支持通过 `test_suites.yaml` 注册所有可执行测试计划，每个计划包含 `name`、`plan_file`、`plan_name`（test_plans 模式下引用）、`env_overrides`、`rounds`、`concurrency`、`success_threshold`、`enabled`、`tags`。

#### Scenario: 环境覆盖
- **WHEN** `env_overrides: {base_url: "https://dev-api.example.com"}`
- **THEN** 框架在 `globals` 加载后用 dev 的 base_url 覆盖文件中定义的值

### Requirement: 退出码约定
系统 SHALL 在命令行执行结束时返回退出码：`0` 表示所有轮次成功率 ≥ 阈值（默认 95%），`1` 表示低于阈值或发生严重错误。

#### Scenario: 通过 CI 判断
- **WHEN** 成功率 96% ≥ 阈值 95%
- **THEN** `runner.py` 退出码 0，Jenkins 标记构建成功

### Requirement: 环境切换支持
系统 SHALL 支持通过 `--env key=value` CLI 参数或 `test_suites.yaml` 的 `env_overrides` 覆盖 `globals` 中的值。`verify_ssl` 默认从环境变量 `PYTHONHTTPSVERIFY` 读取，配置文件显式指定则以配置文件为准。

#### Scenario: CLI 环境覆盖
- **WHEN** `python runner.py --env base_url=https://staging.example.com`
- **THEN** 系统将 `globals.base_url` 替换为 staging 地址后再注入用户变量池
