## ADDED Requirements

### Requirement: YAML 接口定义
系统 SHALL 支持通过 YAML 文件定义接口，包含 `name`（唯一标识）、`method`（GET/POST/PUT/DELETE/PATCH）、`url`（支持 `{{变量}}` 占位符）、`headers`、`body`、`extract`、`asserts`、`is_login`、`login_retry`、`timeout` 字段。

#### Scenario: 定义登录接口
- **WHEN** 用户在 `interfaces` 中定义一个 `name: login` 的接口，设置 `is_login: true`、`login_retry: 2`
- **THEN** 系统将其识别为登录接口，提取的变量自动提升到用户变量池，登录失败时独立重试 2 次

### Requirement: 请求体序列化
系统 SHALL 根据 Content-Type header 决定请求体序列化方式，未显式设置时默认使用 `application/json`（可通过 `globals.default_content_type` 修改）。

#### Scenario: 默认 JSON 序列化
- **WHEN** 接口定义 `body: {username: "{{username}}"}` 且未设置 Content-Type
- **THEN** 系统按 JSON 序列化 body，Headers 自动补充 `Content-Type: application/json`

### Requirement: 测试计划步骤编排
系统 SHALL 支持通过 `test_plan`（单计划列表）或 `test_plans`（多命名计划字典）定义步骤执行流程，每个步骤包含 `id`、`interface`、`repeat`、`delay_between_repeats`、`retry`、`retry_delay`、`failure_handling`、`retry_on_auth_failure`、`params`、`headers`、`body`、`asserts`、`asserts_append`。

#### Scenario: 执行多命名计划
- **WHEN** 配置文件使用 `test_plans` 包含 `smoke_test` 和 `full_flow` 两个计划，用户执行 `--plan-name full_flow`
- **THEN** 系统只执行 `full_flow` 的步骤，`smoke_test` 不执行

### Requirement: 步骤断言覆盖与追加
系统 SHALL 支持步骤级 `asserts`（完全覆盖接口定义）和 `asserts_append`（追加到接口断言后）。

#### Scenario: 步骤追加断言
- **WHEN** 步骤设置 `asserts_append: [{type: response_time, max_ms: 500}]`
- **THEN** 该步骤执行接口已有断言 + 额外的响应时间断言

### Requirement: 配置合并规则
系统 SHALL 支持步骤级 `headers`/`body` 与接口定义的深度合并：同名 key 以步骤为准覆盖，不同 key 保留接口定义的值。

#### Scenario: headers 深度合并
- **WHEN** 接口定义 `headers: {Content-Type: "json", X-Version: "1"}`，步骤定义 `headers: {Content-Type: "form"}`
- **THEN** 最终请求 headers 为 `{Content-Type: "form", X-Version: "1"}`

### Requirement: base_url 多域名支持
系统 SHALL 支持 `globals.base_urls`（命名 URL 映射）和接口/步骤级 `base_url` 字段。解析优先级：步骤 > 接口 > globals.base_url > globals.base_urls.default。URL 模板中通过 `{{base_urls.xxx}}` 引用命名域名。

#### Scenario: 多域名接口
- **WHEN** globals 中 `base_urls: {payment: "https://payment.api.com"}`，接口 URL 为 `{{base_urls.payment}}/payments`
- **THEN** 系统将 URL 解析为 `https://payment.api.com/payments`

#### Scenario: 接口级 base_url 覆盖
- **WHEN** globals.base_url 为 `https://default.api.com`，接口 `base_url: "https://auth.api.com"`，接口 URL 为 `{{base_url}}/login`
- **THEN** 实际请求 URL 为 `https://auth.api.com/login`
