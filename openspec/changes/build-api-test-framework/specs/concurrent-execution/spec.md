## ADDED Requirements

### Requirement: 批次拆分
系统 SHALL 自动将 `--rounds` 总轮次按 `N = min(concurrency, available, remaining)` 拆分为多个串行批次。启动时若池中账号数 < `--rounds`，打印警告并继续。

#### Scenario: 10 账号 50 轮 10 并发
- **WHEN** `--rounds 50 --concurrency 10`，池中 10 个账号全部可用
- **THEN** 系统拆分为 5 个批次，每批 10 轮，账号每批回收复用

### Requirement: asyncio 协程并发
系统 SHALL 使用 `asyncio.gather` 在同一批内启动 N 个虚拟用户并行执行测试计划。非功能需求：单机 ≥200 用户稳定无崩溃。

#### Scenario: 并发执行
- **WHEN** `--concurrency 5`，一批启动 5 个协程
- **THEN** 5 个用户同时执行各自的测试计划步骤

### Requirement: 斜坡启动
系统 SHALL 支持 `--ramp-up N`，每启动一个用户后等待 N 秒，模拟流量渐变。

#### Scenario: 2 秒斜坡启动
- **WHEN** `--concurrency 5 --ramp-up 2`
- **THEN** 用户 1 立即启动，用户 2 等 2s，用户 3 等 4s，...，用户 5 等 8s 启动

### Requirement: 优雅退出
系统 SHALL 收到 `SIGTERM`/`Ctrl+C` 时：暂停 `user_timeout` 计时器 → 等待当前批次完成 → 正常回收账号 → 生成已完成批次的报告（标注 interrupted）→ 退出流程。

#### Scenario: 中断后生成部分报告
- **WHEN** 测试执行到第 3/10 批次时收到 Ctrl+C
- **THEN** 第 3 批次完成后生成基于前 3 批数据的 HTML+JSON 报告，控制台输出退出码 1

### Requirement: 单用户计划超时
系统 SHALL 支持 `globals.user_timeout`，超时后强制终止该用户并标记失败。

#### Scenario: 用户超时
- **WHEN** `user_timeout: 300`，用户 A 执行 310 秒仍未完成
- **THEN** 用户 A 被终止标记超时失败，同一批次其他用户不受影响

### Requirement: HTTP 请求超时
系统 SHALL 支持 `globals.timeout` 全局 HTTP 请求超时，单个接口可通过 `interfaces[].timeout` 覆盖。优先级：接口定义 > globals。

#### Scenario: 接口级超时覆盖
- **WHEN** `globals.timeout: 30`，`interfaces` 中 `get_order_list` 设置 `timeout: 60`
- **THEN** `get_order_list` 接口使用 60 秒超时，其他接口使用 30 秒全局超时
