## ADDED Requirements

### Requirement: 内置断言类型
系统 SHALL 提供 7 种内置断言：`status_code`、`jsonpath`、`contains`、`header`、`script`（纯表达式，无 import）、`response_time`（`max_ms`）、`json_schema`（引用外部 Schema 文件）。

#### Scenario: 验证状态码与业务码
- **WHEN** 接口 `asserts` 包含 `{type: status_code, expected: 200}` 和 `{type: jsonpath, expression: "$.code", expected: 0}`
- **THEN** 系统依次校验 HTTP 状态码为 200，JSONPath `$.code` 为 0。任意一条失败则标记为断言失败

### Requirement: 自定义断言注册
系统 SHALL 支持在 YAML 顶级字段 `custom_assertions` 注册可复用断言，通过 `ref: <name>` 在接口或步骤中引用，支持参数覆盖和 `negate: true` 反转。

#### Scenario: 注册并引用自定义断言
- **WHEN** `custom_assertions` 中注册 `business_code_ok`（type: jsonpath, expression: "$.code", operator: equals, expected: 0），接口 `asserts` 中写 `{ref: business_code_ok}`
- **THEN** 执行时等效于内置断言校验 `$.code == 0`

### Requirement: 10 种操作符
系统 SHALL 在自定义断言中支持 `equals`、`not_null`、`is_empty`、`gt`、`lt`、`gte`、`lte`、`in_list`、`contains`、`regex`、`length_gt` 操作符。

#### Scenario: 数组长度校验
- **WHEN** 自定义断言使用 `operator: length_gt, expected: 0`
- **THEN** 提取的值必须是数组且长度 > 0

### Requirement: 启动编译期校验
系统 SHALL 在测试启动前（任何 HTTP 请求发出之前）校验：接口引用是否存在、是否存在循环依赖（Kahn 拓扑排序检测）。不通过立即退出（exit 1）。

#### Scenario: 检测循环依赖
- **WHEN** `test_plan` 中 step_a 依赖 step_c，step_b 依赖 step_a，step_c 依赖 step_b 形成环
- **THEN** 系统启动时报错退出，输出环路径 `step_b → step_c → step_a → step_b`

#### Scenario: 检测不存在接口
- **WHEN** 步骤引用 `interface: nonexistent_api` 但 `interfaces` 列表中无此名称
- **THEN** 系统启动时报错退出

### Requirement: 失败处理策略
系统 SHALL 支持 `failure_handling: stop`（重试耗尽后立即终止该用户，不等同批次其他用户）和 `failure_handling: continue`（重试耗尽后继续执行下一步）。终止后账号保持 active 状态，批次结束时统一回收。

#### Scenario: stop 后用户终止
- **WHEN** 步骤 fail_handling 为 `stop`，重试全部耗尽
- **THEN** 该用户立即终止，后续步骤跳过，同一批次其他用户不受影响。账号保持 active，批次结束时回收
