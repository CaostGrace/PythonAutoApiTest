## ADDED Requirements

### Requirement: 双格式报告输出
系统 SHALL 在测试完成后生成两份报告：`report_{plan_name}_{timestamp}.html`（可视化，适合人工阅读）和 `report_{plan_name}_{timestamp}.json`（结构化，供 CI 解析）。HTML 报告由 JSON 数据通过 Jinja2 模板渲染，为完整独立文件（内嵌 CSS/JS）。

#### Scenario: 报告命名含时间戳
- **WHEN** 执行 `full_flow` 计划，完成时间 2026-06-11 12:05:30
- **THEN** 输出 `reports/report_full_flow_2026-06-11_12-05-30.html` 和 `reports/report_full_flow_2026-06-11_12-05-30.json`

### Requirement: HTML 报告 11 个模块
系统 SHALL 在 HTML 报告中包含：报告头部、仪表盘 Dashboard、测试结论、执行时间线（甘特图）、用户详情列表（可展开步骤详情）、接口级聚合统计、失败详情汇总、依赖链分析、账号使用统计、环境信息、附件导出。

#### Scenario: 仪表盘通过率色调
- **WHEN** 通过率 ≥ 阈值
- **THEN** 仪表盘卡片显示绿色主题（`#27ae60`），结论为 PASS ✅

#### Scenario: 仪表盘不通过率色调
- **WHEN** 通过率 < 阈值
- **THEN** 仪表盘卡片显示红色主题（`#e74c3c`），结论为 FAIL ❌

### Requirement: 敏感字段脱敏
系统 SHALL 在报告中对 `globals.sensitive_fields` 列表中的字段值替换为 `***`，支持通配符 `*token*`。不配置则不脱敏。

#### Scenario: 脱敏 password 和 token
- **WHEN** `sensitive_fields: ["password", "*token*"]`，响应体含 `{"password":"secret","csrf_token":"abc"}`
- **THEN** 报告中 `password` 和 `csrf_token` 的值显示为 `***`

### Requirement: 逐请求详细日志
系统 SHALL 支持 `globals.verbose_request_log: true`，在报告目录生成 `requests_{plan_name}.log`，记录每轮每个用户每次请求的完整入参和响应数据。

#### Scenario: 开启详细日志
- **WHEN** `verbose_request_log: true`，用户 alice 执行 3 个步骤
- **THEN** `requests_full_flow.log` 包含 alice 每个步骤的请求 URL/Headers/Body 和响应 Status/Headers/Body

### Requirement: JSON Report Schema
系统 SHALL 按 Schema 输出 `report.json`，字段含 `meta`、`summary`、`error_distribution`、`users[].steps[]`、`interface_stats`、`failures`、`dependency_chain`、`account_stats`、`environment`。性能指标（`avg_ms`/`p50_ms`/`p90_ms`/`p99_ms`）仅统计每次 repeat 的首次成功调用，排除重试和重登请求。

#### Scenario: P99 排除重试数据
- **WHEN** 某步骤首次调用 200ms 成功，repeat 第 2 次重试 5 次（30s/20s/15s/10s/200ms）
- **THEN** 该步骤的 p99_ms 仅计入 200ms 的首次调用，重试数据不污染百分位数

#### Scenario: JSON 可被 CI 解析
- **WHEN** 测试完成
- **THEN** `report.json` 可通过 `summary.conclusion` 字段判断 PASS/FAIL，通过 `summary.pass_rate` 获取百分比
