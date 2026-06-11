## ADDED Requirements

### Requirement: CSV 账号加载
系统 SHALL 从 CSV 文件加载账号，至少包含 `username`、`password` 列，自定义列自动注入用户变量池。账号对象包含不可变字段（username/password/extra）和可变字段（state/session）。

#### Scenario: 加载账号文件
- **WHEN** `accounts.csv` 包含 `alice@example.com,pass123` 和 `bob@example.com,pass456` 两行
- **THEN** 账号池初始化 2 个 idle 账号

### Requirement: 四态状态机
系统 SHALL 维护账号的四个状态：`idle`（可用）→ `allocated`（已分配）→ `active`（已登录，session 有效）→ 批次结束时 `recycle_all_active()` 统一清 session 转 `idle`。登录重试全部失败则 `discarded`（永久移除）。

#### Scenario: 账号完整生命周期
- **WHEN** 批次开始取出 3 个 idle 账号，2 个登录成功，1 个登录重试全部失败
- **THEN** 2 个 active 账号执行测试计划，1 个 discarded。批次结束时 2 个 active 的 session 清空转 idle 回池

### Requirement: 批次内独占
系统 SHALL 保证同一批次内各虚拟用户使用独立账号，互不共享。

#### Scenario: 避免账号互踢
- **WHEN** 批次并发 10 个用户
- **THEN** 系统分配 10 个不同账号，不会出现两个用户共用一个账号

### Requirement: asyncio.Lock 线程安全
系统 SHALL 使用 `asyncio.Lock` 保护账号池的 acquire/recycle/discard 操作。

#### Scenario: 并发安全分配
- **WHEN** 10 个协程同时调用 `acquire(1)`
- **THEN** 每个协程获得不同的账号，无重复分配

### Requirement: 回收清 session
系统 SHALL 在 `recycle()` 时清除账号的 `session` 字段（含 token/Cookie jar/所有提取变量），不修改 `username`/`password` 等持久字段。

#### Scenario: 跨批次 session 隔离
- **WHEN** 第 1 批次用户登录后 token 为 "abc"，批次结束回收
- **THEN** 第 2 批次同一账号重新登录，session 为空，token 重新获取
