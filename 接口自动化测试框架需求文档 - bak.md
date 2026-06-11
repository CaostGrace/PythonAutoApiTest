# 接口自动化测试框架 — 需求规格说明书

> **文档版本**：v1.0  
> **最后更新**：2026-06-11

---

## 目录

- [1. 项目背景与目标](#1-项目背景与目标)
  - [1.1 背景](#11-背景)
  - [1.2 目标](#12-目标)
- [2. 核心功能需求](#2-核心功能需求)
  - [2.1 接口配置管理](#21-接口配置管理)
  - [2.2 响应提取规则](#22-响应提取规则)
  - [2.3 登录接口特殊处理](#23-登录接口特殊处理)
  - [2.4 参数依赖与变量引用](#24-参数依赖与变量引用)
  - [2.5 测试计划配置](#25-测试计划配置)
  - [2.6 账号池与批次执行](#26-账号池与批次执行)
  - [2.7 断言与失败处理](#27-断言与失败处理)
  - [2.8 超时控制](#28-超时控制)
  - [2.9 报告生成](#29-报告生成)
- [3. 非功能需求](#3-非功能需求)
- [4. 输入输出约定](#4-输入输出约定)
  - [4.1 输入](#41-输入)
  - [4.2 输出](#42-输出)
- [5. 完整配置示例](#5-完整配置示例)
- [6. 运行示例](#6-运行示例)
  - [6.1 本地运行](#61-本地运行)
- [7. 技术栈](#7-技术栈)
- [8. 后续扩展](#8-后续扩展)
- [9. 附录：建议目录结构](#9-附录建议目录结构)
- [10. CI/CD 集成](#10-cicd-集成)
  - [10.1 退出码约定](#101-退出码约定)
  - [10.2 Jenkins Pipeline](#102-jenkins-pipeline)

---

## 1. 项目背景与目标

### 1.1 背景

现有业务涉及多个 API 接口，接口之间存在依赖关系（如登录接口产生 token，后续接口需携带该 token）。需要模拟多个真实用户同时执行业务流程，验证接口功能正确性及系统在多用户并发下的稳定性。

### 1.2 目标

开发一个**轻量级、命令行驱动、支持 CI 集成**的接口自动化测试框架，具备以下核心能力：

| 能力 | 说明 |
|---|---|
| **接口与测试计划配置** | 定义接口、步骤顺序、重复次数、参数依赖、断言 |
| **虚拟用户模式** | 每个用户使用独立账号，完整执行测试计划，多用户并行（并发数可配置） |
| **账号池管理** | 账号独占分配，登录成功回收复用，失败丢弃 |
| **参数依赖** | 显式依赖声明，支持从数组响应中随机取值 |
| **断言与容错** | 接口断言、自动重登、超时控制 |
| **报告生成** | 本地 HTML + JSON 报告，便于 CI 集成判断成功/失败 |

---

## 2. 核心功能需求

### 2.1 接口配置管理

接口定义存储在配置文件（YAML / JSON）中，每个接口包含以下字段：

| 字段 | 类型 | 说明 |
|---|---|---|
| `name` | `string` | 接口名称，唯一标识，用于测试计划中引用 |
| `method` | `string` | `GET` / `POST` / `PUT` / `DELETE` / `PATCH` |
| `url` | `string` | 支持 `{{变量}}` 占位符，如 `{{base_url}}/api/user/{{userId}}` |
| `headers` | `object` | 键值对，支持变量 |
| `body` | `object` / `string` | 支持 JSON、表单、纯文本，支持变量。序列化方式由 `Content-Type` header 决定。未显式设置 `Content-Type` 时，默认按 `application/x-www-form-urlencoded` 格式处理 |
| `extract` | `array` | 从响应中提取变量并存储（见 [2.2](#22-响应提取规则)） |
| `asserts` | `array` | 对响应进行校验的断言规则（见 [2.7](#27-断言与失败处理)） |
| `is_login` | `boolean` | 标记是否为登录接口（每个用户仅执行一次） |

### 2.2 响应提取规则

支持从以下来源提取变量：

| 提取方式 | 示例 |
|---|---|
| **JSONPath** | `$.data.token` |
| **正则表达式** | `"token":"(.*?)"` |
| **响应 Header** | `X-Token` |
| **状态码** | 提取状态码为变量 |

提取的变量存储到**用户级变量池**，后续步骤可通过依赖语法引用。

> **特别支持**：当提取结果为数组时（如 `$.data.orders[*].id` 返回 `[11, 22, 33, 44, 55]`），该变量保持列表类型，供后续步骤随机取值。

### 2.3 登录接口特殊处理

**标记方式**：在接口配置中设置 `is_login: true`。

**执行逻辑**：

1. 每个虚拟用户在开始执行测试计划前，先执行一次登录接口
2. 登录成功后，从响应中提取的 token 等凭证存入用户级变量池
3. 后续接口可通过 `{{token}}` 或 `{{step_id.token}}` 引用（见 [2.4.1](#241-变量引用语法)）

**自动重登流程**：当任意接口返回 HTTP 401 时：

1. 重新执行登录接口，获取新 token
2. 用新 token 重试当前失败的接口（**重登专用重试 1 次，不占用 retry 额度**）
3. 若重登失败或重试仍然失败，且仍有 retry 剩余次数，继续按普通失败逻辑重试
4. 若所有重试耗尽，标记该用户本轮失败

### 2.4 参数依赖与变量引用

#### 2.4.1 变量引用语法

框架提供两套变量引用方式：

| 语法 | 说明 | 示例 |
|---|---|---|
| `{{var_name}}` | 无前缀，从当前执行上下文中查找 | `{{token}}`、`{{username}}` |
| `{{step_id.var_name}}` | 带步骤前缀，引用指定步骤提取的变量值 | `{{login_step.token}}` |
| `{{step_id.var_name\|random}}` | 若变量是列表，随机选一项；否则返回原值 | `{{get_orders.orderIds\|random}}` |

**无前缀 `{{var_name}}` 的上下文查找顺序**（按优先级）：

1. 当前步骤的 `params` 注入变量（步骤配置传入）
2. 用户级变量池（由 `is_login` 步骤提升、CSV 自动注入、`globals` 注入）

#### 2.4.2 依赖声明方式

在测试计划的每个步骤中，通过 `params` / `headers` / `body` 字段直接使用占位符，无需额外的 `depends_on` 块。框架自动解析占位符并检查依赖步骤是否已执行。

```yaml
test_plan:
  - id: step_login
    interface: login
  - id: step_get_orders
    interface: get_order_list
    params:
      token: "{{step_login.token}}"
  - id: step_update_order
    interface: update_order
    params:
      orderId: "{{step_get_orders.orderIds|random}}"
      token: "{{step_login.token}}"
```

#### 2.4.3 变量作用域与穿透规则

变量的注入与引用链路如下：

```
① CSV 文件          → 用户启动时自动注入 → 用户变量池 {{username}}, {{password}}
② globals 配置      → 启动时自动注入     → 用户变量池 {{base_url}}, {{timeout}} 等
③ 登录 (is_login)   → 提取变量提升       → 用户变量池 {{token}}, {{userId}}
④ 步骤 params/body  → 执行时注入         → 本步骤变量上下文（覆盖同名变量）
⑤ 普通步骤 extract  → 存为步骤级变量     → 仅通过 {{step_id.var_name}} 引用
```

#### 2.4.4 依赖检查与错误处理

- 执行前解析所有 `{{...}}` 占位符，检查所依赖的步骤 ID 是否存在且已成功执行
- 若依赖步骤未提供所需变量（如提取的变量为空），报错并停止该用户执行
- 若 `|random` 作用于空列表，报错并停止

### 2.5 测试计划配置

测试计划定义了一个虚拟用户要执行的完整业务流程。

| 配置项 | 说明 |
|---|---|
| `id` | 步骤唯一标识，供其他步骤引用 |
| `interface` | 引用已定义的接口名称 |
| `repeat` | 该步骤重复执行的次数（如登录后查询订单接口重复 3 次） |
| `delay_between_repeats` | 每次重复间的等待秒数（可选） |
| `failure_handling` | 失败后行为：`stop`（停止计划）/ `continue`（继续下一步）。在重试全部耗尽后才触发判断 |
| `retry` | 接口调用失败时的重试次数（不含首次）。重试时完整重新执行：变量替换 → HTTP 请求 → 响应提取 → 断言验证 |
| `retry_on_auth_failure` | 收到 401 时是否触发自动重登并重试 |
| `params` | 可选，向当前步骤注入变量值（见下方说明） |
| `headers` | 可选，深度合并接口定义中的 headers |
| `body` | 可选，深度合并接口定义中的 body |

**`params` 的作用**：

- `params` 是一个变量注入层，其中的键值对在执行前注入到当前步骤的变量上下文
- 接口定义中通过 `{{var_name}}` 引用这些值
- 同等优先级下，`params` 中的键会覆盖用户变量池中的同名变量
- 与 `headers` / `body` 的区别：`params` 注入的是变量（供 `{{}}` 引用），而 `headers` / `body` 直接覆盖接口定义的请求头和请求体

**深度合并规则**（`steps.headers` / `steps.body`）：

步骤级别的 `headers` / `body` 与接口定义的同名字段进行深度合并：

- 同层级的同名 key → 以步骤为准覆盖
- 不同 key → 保留接口定义的值
- 用户只需传入需要追加/覆盖的字段，无需完整重定义

**执行顺序**：

- 严格按 `test_plan` 列表顺序执行。某步骤如有 `repeat > 1`，重复完该步骤后再进入下一步
- **重试作用域**：`retry` 作用于每次重复而非整个步骤——每次重复的首次调用独立享有 `retry` 次重试额度，各次重复之间不共享

### 2.6 账号池与批次执行

#### 2.6.1 账号池

账号从 CSV 文件加载：

```csv
username,password,extra
alice@example.com,pass123,
bob@example.com,pass456,
```

**核心规则**：

| 规则 | 说明 |
|---|---|
| **批次内独占** | 同一批次内的各虚拟用户使用独立账号，互不共享（避免互踢） |
| **批次间回收** | 当前批次执行完毕后，登录成功的账号回收至账号池供后续批次复用；登录失败的账号丢弃（不放回，避免脏账号反复尝试） |
| **步骤失败不影响回收** | 若某账号本批次登录成功，但后续步骤中因 token 过期等原因触发重登失败，该账号仍算已登录成功，批次结束后回收 |
| **CSV 变量自动注入** | CSV 各列名（`username`、`password` 及自定义列）在用户启动时自动注入到该用户变量池 |

#### 2.6.2 批次执行

框架自动将总轮次拆分为多个批次串行执行：

- 用户配置：`--rounds`（总执行轮次）、`--concurrency`（每批次并发用户数）
- 每批次开始时，从账号池中取出 N 个账号：`N = min(concurrency, 当前池中可用账号数, 剩余轮次)`
- 启动 N 个虚拟用户并行执行完整测试计划
- 等待该批次所有用户执行完毕（或超时），收集结果
- 登录成功的账号回收至池中，登录失败的账号丢弃
- 进入下一批次，重复直到轮次完成或账号池耗尽
- 启动时若池中账号数 < `--rounds`，打印警告并继续

**示例**：10 个账号，`--rounds=50`，`--concurrency=10`，假设所有账号登录成功率 100%

| 批次 | 人数 | 执行轮次 | 结果 |
|---|---|---|---|
| 第 1 批 | 10 | 10 轮 | 10 个账号全部回收 |
| 第 2 批 | 10 | 10 轮 | 10 个账号全部回收 |
| ... | 循环 5 次 | 共 50 轮 | — |

#### 2.6.3 并发控制

- 同一批次内多虚拟用户同时执行（使用 `asyncio` 协程并发）
- 支持可选的**斜坡启动**：通过 `--ramp-up` 参数配置，每启动一个用户后等待 N 秒，模拟流量渐变

### 2.7 断言与失败处理

#### 断言类型

| 类型 | 配置示例 |
|---|---|
| **状态码断言** | `type: status_code, expected: 200` |
| **JSONPath 断言** | `type: jsonpath, expression: "$.code", expected: 0` |
| **响应体包含文本** | `type: contains, expected: "success"` |
| **响应 Header 断言** | `type: header, name: "Content-Type", expected: "application/json"` |
| **自定义脚本** | `type: script, script: "len(response.json()['data']) > 0"`（Python 表达式） |

#### 失败处理策略

- 单个接口失败后，根据 `failure_handling` 决定停止还是继续
- 普通失败（非 401）走 `retry` 重试计数器
- 401 响应先触发自动重登 + 重登专用重试（不计入 `retry`），若仍失败再走 `retry` 重试

### 2.8 超时控制

| 超时类型 | 说明 |
|---|---|
| **HTTP 请求超时** | 可全局配置（如 30 秒），单个接口也可覆盖 |
| **单用户计划超时** | 通过 `user_timeout` 全局配置（如 300 秒），超时后强制终止该用户并标记失败 |

### 2.9 报告生成

测试完成后在指定目录生成两份报告：

- `report.html` — 可视化 HTML 报告，适合人类阅读和邮件归档
- `report.json` — 结构化数据，供 CI 系统自动化解析

两份报告的数据源保持一致，HTML 报告由 JSON 数据渲染生成。

#### 2.9.1 HTML 报告内容要求

HTML 报告采用**卡片式布局**，自上而下包含以下模块，生成的报告必须是完整的、不截断的最终版本。

---

**一、报告头部**

- 报告标题 + 框架版本号
- 测试计划名称
- 测试执行时间范围（开始 ~ 结束）
- 测试总耗时

**二、概览仪表盘（Dashboard）**

以卡片网格形式展示核心指标。通过率 ≥ 阈值时显示绿色主题，否则红色主题。

| 指标类别 | 具体字段 |
|---|---|
| 执行概况 | 总轮次（用户数）、成功轮次、失败轮次、通过率 |
| 请求概况 | 总请求数、成功请求数、失败请求数、请求成功率 |
| 性能指标 | 平均响应时间、P50/P90/P99 响应时间、最大/最小响应时间 |
| 吞吐量 | 每秒请求数（RPS） |
| 错误分布 | 断言失败 / 超时 / 网络错误 / 服务器错误 5xx |
| 批次信息 | 总批次数 |

**三、测试结论**

- 结论标记：PASS ✅ / FAIL ❌（根据成功率阈值判定）
- 成功率与阈值的对比（如 "96.0% ≥ 95.0% → PASS"）
- 简短总结分析（由框架自动生成：统计所有失败记录，按失败类型/接口聚合，取 Top-3 失败原因并计算占比，组装为模板化语句）
- 失败根因归类（Top-N 失败原因及其出现次数）

**四、执行时间线（Timeline / Gantt 图）**

- X 轴为时间，Y 轴为用户名
- 成功用户显示为绿色条，失败用户显示为红色条
- 鼠标悬停可查看该用户的开始时间、耗时、步骤数

**五、用户详情列表**

表格列出每个虚拟用户的执行详情，每行支持展开步骤详情面板：

| 字段 | 说明 |
|---|---|
| 用户名 | 该用户使用的账号 |
| 所属批次 | 第几批次执行 |
| 登录状态 | ✅ 成功 / ❌ 失败 / — 无需登录 |
| 总步骤数 | 计划中的步骤总数 |
| 成功步骤数 | — |
| 失败步骤数 | — |
| 总耗时 | 该用户从开始到结束的耗时 |
| 平均步骤耗时 | — |
| 状态 | 通过 / 失败 / 超时 |
| 操作 | 展开详情按钮 |

**步骤详情面板**内容：

| 字段 | 说明 |
|---|---|
| 步骤 ID | 如 `step_login` |
| 接口名称 | 如 `login` |
| 方法 + URL | 实际请求的方法和完整 URL（变量已替换） |
| 请求头 | 实际发送的请求头 |
| 请求体 | 实际发送的请求体（JSON 格式化，敏感字段脱敏为 `***`） |
| 响应状态码 | 如 `200` |
| 响应头 | 关键响应头 |
| 响应体 | 响应体摘要（默认前 2000 字符，可配置） |
| 响应时间 | 该步骤耗时（ms） |
| 断言结果 | 每条断言单独显示通过 ✅ / 失败 ❌，并附期望值和实际值 |
| 提取变量 | 该步骤提取的变量键值对列表 |
| 重试记录 | 每次重试的时间、原因、结果 |
| 自动重登标记 | 若触发了自动重登，显示重登时间及结果 |

**六、接口级聚合统计**

| 字段 | 说明 |
|---|---|
| 接口名称 | — |
| 请求总次数 | 成功次数 / 失败次数 |
| 成功率 | — |
| 响应时间 (ms) | 平均 / 最小 / 最大 / P50 / P90 / P99 |
| 状态码分布 | 如 `200: 95次, 401: 3次, 500: 2次` |
| 断言失败数 | — |
| 超时次数 | — |
| 平均响应体大小 (bytes) | — |

每行接口名称可点击，展开后显示该接口在每个用户每次调用的明细列表。

**七、失败详情汇总**

| 字段 | 说明 |
|---|---|
| 所属用户 | 哪个用户的哪个步骤 |
| 接口名称 | — |
| 失败类型 | 断言失败 / 超时 / 网络错误 / HTTP 错误码 / 其他 |
| 失败原因 | 具体描述 |
| 请求摘要 | 方法 + URL 简写 |
| 响应摘要 | 状态码 + 响应体前 200 字符 |
| 变量快照 | 失败时该用户的变量池快照 |
| 触发重登 | 是否触发了自动重登，结果如何 |

支持按失败类型**过滤和排序**。

**八、依赖链分析**

可视化展示步骤间的依赖关系：

```
step_login ──┬──> step_get_orders ──> step_update_order (依赖 get_orders.orderIds)
             │
             └──> 被所有后续步骤依赖 (token)
```

- 标记出依赖断裂的链路（如某个步骤失败导致下游步骤被跳过）
- 统计因依赖失败而被跳过的步骤数

**九、账号使用统计**

展示账号池在本次测试中的全生命周期：

| 字段 | 说明 |
|---|---|
| 账号总数 | CSV 加载的账号总数 |
| 各批次账号分配 | 每批次从池中取出 X 个，回收 Y 个，丢弃 Z 个 |
| 账号登录成功率 | 所有登录尝试中成功/失败的比例 |
| 各账号登录详情 | 每个账号在各批次的登录状态、使用时间、所属批次 |
| 复用次数 | 每个账号被复用的批次次数 |
| 丢弃账号列表 | 因登录失败而被丢弃的账号及失败原因 |
| 账号池耗尽标记 | 账号耗尽时显示跳过的轮次数 |

账号详情支持展开查看各批次登录情况（成功 ✅ / 失败 ❌）、每次登录的响应信息和耗时。

**十、环境信息**

| 字段 | 说明 |
|---|---|
| 运行主机 | hostname 或 IP |
| Python 版本 | — |
| 操作系统 | — |
| 依赖版本 | `httpx`, `pyyaml` 等关键包的版本 |
| 命令行参数 | 完整的启动命令（敏感信息脱敏） |

**十一、附件与导出**

- 完整日志文件下载链接（`test.log`）
- JSON 报告下载链接
- 原始请求/响应完整数据包下载链接（ZIP 压缩，可选）

#### 2.9.2 HTML 报告视觉设计要求

- **响应式布局**：适配桌面和移动端
- **配色方案**：通过绿 `#27ae60` / 失败红 `#e74c3c` / 警告橙 `#f39c12` / 信息蓝 `#3498db`
- **交互功能**（轻量级，不依赖大型前端框架）：
  - 表格排序（点击列头排序）
  - 关键词搜索/过滤
  - 折叠/展开详情
  - 一键复制 JSON 报告内容
- **打印友好**：CSS 媒体查询确保打印时布局清晰
- **数据可视化**（可选，使用 Chart.js CDN 或纯 CSS 图表）：
  - 饼图：错误分布
  - 柱状图：各接口平均响应时间对比
  - 折线图：不同批次的成功率趋势

---

## 3. 非功能需求

| 需求项 | 要求 |
|---|---|
| **并发能力** | 单机支持至少 200 个虚拟用户同时执行（每个用户执行多个步骤），稳定无崩溃 |
| **扩展性** | 暂不需要分布式；代码结构应允许后续扩展 |
| **可靠性** | 账号独占机制必须保证线程安全，避免同一账号被同时分配给多个用户 |
| **易用性** | 所有配置通过 YAML 文件完成，无需编写 Python 代码（除可选的断言脚本） |
| **可观测性** | 执行过程输出简洁日志（INFO 显示批次进度，DEBUG 显示请求/响应） |
| **运行环境** | Python 3.10+，依赖库：`httpx`, `pyyaml`, `jinja2`, `jsonpath-ng`, `tenacity` |
| **虚拟环境** | 项目运行在 venv 虚拟环境中，提供 Windows/Linux 初始化脚本 |

---

## 4. 输入输出约定

### 4.1 输入

- **测试计划文件（YAML）**：包含 `globals`, `interfaces`, `test_plan` 三个顶级字段。`globals` 中所有键值对自动注入到用户级变量池，可通过 `{{变量名}}` 引用。
- **账号文件（CSV）**：至少包含 `username`, `password` 列，各列值自动注入用户变量池。

**命令行参数**：

| 参数 | 说明 | 默认值 | 示例 |
|---|---|---|---|
| `--plan` | 测试计划 YAML 文件路径 | `./plan.yaml` | `--plan ./config/plan.yaml` |
| `--accounts` | 账号 CSV 文件路径 | `./accounts.csv` | `--accounts ./config/accounts.csv` |
| `--rounds` | 总执行轮次 | `1` | `--rounds 100` |
| `--concurrency` | 每批次并发用户数 | `1` | `--concurrency 10` |
| `--report-dir` | 报告输出目录 | `./reports` | `--report-dir ./output` |
| `--success-threshold` | 成功率阈值（0-100） | `95` | `--success-threshold 90` |
| `--log-level` | 日志级别（`DEBUG` / `INFO` / `WARNING`） | `INFO` | `--log-level DEBUG` |
| `--ramp-up` | 斜坡启动间隔（秒），每启动一个用户后等待该时长 | `0` | `--ramp-up 2` |

### 4.2 输出

| 输出 | 说明 |
|---|---|
| **报告文件** | `{report_dir}/report.html` + `{report_dir}/report.json` |
| **日志文件** | `{report_dir}/test.log`（可选） |
| **控制台输出** | 实时进度（批次完成数、当前成功率等） |
| **退出码** | `0`（通过）或 `1`（失败） |

---

## 5. 完整配置示例

```yaml
# plan.yaml
globals:
  base_url: "https://api.example.com"
  timeout: 30
  user_timeout: 300

interfaces:
  - name: login
    method: POST
    url: "{{base_url}}/login"
    headers:
      Content-Type: "application/json"
    body:
      username: "{{username}}"       # 来自 CSV 自动注入
      password: "{{password}}"       # 来自 CSV 自动注入
    extract:
      - name: token
        type: jsonpath
        expression: "$.data.token"
      - name: userId
        type: jsonpath
        expression: "$.data.userId"
    asserts:
      - type: status_code
        expected: 200
      - type: jsonpath
        expression: "$.code"
        expected: 0
    is_login: true                   # 标记为登录接口，提取变量提升到用户级变量池

  - name: get_order_list
    method: GET
    url: "{{base_url}}/orders"
    headers:
      Authorization: "Bearer {{token}}"   # 引用登录步骤提升的变量
    extract:
      - name: orderIds
        type: jsonpath
        expression: "$.data.orders[*].id"   # 返回列表 [11, 22, 33, 44, 55]
    asserts:
      - type: status_code
        expected: 200

  - name: update_order
    method: POST
    url: "{{base_url}}/order/update"
    headers:
      Authorization: "Bearer {{token}}"     # 引用登录步骤提升的变量
    body:
      orderId: "{{orderId}}"                # 占位符，由步骤 params 注入
      status: "shipped"
    asserts:
      - type: status_code
        expected: 200

test_plan:
  - id: step_login
    interface: login
    repeat: 1
    failure_handling: stop
    retry: 2
    retry_on_auth_failure: true

  - id: step_get_orders
    interface: get_order_list
    repeat: 1
    params:
      token: "{{step_login.token}}"         # 显式传入，覆盖用户变量池中的同名变量

  - id: step_update_order
    interface: update_order
    repeat: 3
    delay_between_repeats: 0.5
    params:
      token: "{{step_login.token}}"
      orderId: "{{step_get_orders.orderIds|random}}"   # 从上一步的数组响应中随机取一个
```

---

## 6. 运行示例

### 6.1 本地运行

**最简用法**（全部使用默认值）：

```bash
# 前提：项目根目录下有 plan.yaml 和 accounts.csv
python runner.py
```

**完整用法**（显式指定所有参数）：

```bash
# 1. 创建并激活虚拟环境
python -m venv .venv
.venv\Scripts\activate          # Windows
# source .venv/bin/activate     # Linux

# 2. 安装依赖
pip install -r requirements.txt

# 3. 执行测试
python runner.py \
  --plan examples/plan.yaml \
  --accounts examples/accounts.csv \
  --rounds 100 \
  --concurrency 10 \
  --ramp-up 0 \
  --report-dir ./reports \
  --success-threshold 95
```

---

## 7. 技术栈

| 组件 | 选型 | 说明 |
|---|---|---|
| **语言** | Python 3.10+ | — |
| **HTTP 客户端** | `httpx` | 支持异步、HTTP/2 |
| **配置解析** | `pyyaml` | 加载 YAML 配置文件 |
| **报告生成** | `jinja2` | 渲染 HTML 报告模板 |
| **JSONPath** | `jsonpath-ng` | 提取 JSON 响应中的值 |
| **重试与容错** | `tenacity` | 实现接口重试逻辑 |
| **并发控制** | `asyncio`（标准库） | 原生协程并发 |
| **日志** | `logging`（标准库） | — |
| **命令行解析** | `argparse`（标准库） | — |

---

## 8. 后续扩展

> 以下特性为当前版本暂不包含的规划方向：

- Web 界面 + REST API
- 支持从数据库提取/验证数据
- 分布式执行（多 Worker 节点）
- 实时监控 Dashboard
- 更多协议支持（gRPC、Dubbo、WebSocket）

---

## 9. 附录：建议目录结构

```
auto_test_framework/
├── runner.py                 # 命令行入口
├── Jenkinsfile               # Jenkins Pipeline 脚本（代码入库，SCM 自动加载）
├── config_loader.py          # 加载 YAML 配置（globals / interfaces / test_plan）
├── executor.py               # 批次调度引擎（账号池管理、批次拆分、并发控制）
├── user_runner.py            # 单用户执行器（计划顺序执行、重试、自动重登）
├── http_client.py            # 异步 HTTP 封装（基于 httpx）
├── variable_resolver.py      # 变量解析引擎（{{step_id.var_name}}、|random、上下文查找）
├── extractor.py              # 响应提取器（JSONPath / 正则 / Header / 状态码）
├── assertor.py               # 断言引擎（状态码 / JSONPath / contains / header / 脚本）
├── reporter.py               # 报告生成器（HTML + JSON，含概览/用户详情/接口统计/失败详情/账号统计/依赖链）
├── logger.py                 # 日志配置
├── exceptions.py             # 自定义异常
├── utils.py                  # 辅助函数
├── requirements.txt          # Python 依赖列表
├── setup_venv.ps1            # 虚拟环境初始化脚本 (Windows / 开发环境)
├── setup_venv.sh             # 虚拟环境初始化脚本 (Linux / CI 环境)
├── .gitignore                # Git 忽略规则（.venv/ reports/ __pycache__/ 等）
├── README.md                 # 项目说明文档
├── examples/
│   ├── plan.yaml             # 完整示例：globals + interfaces + test_plan
│   └── accounts.csv          # 示例账号文件（username,password 格式）
└── templates/
    └── report_template.html  # Jinja2 HTML 报告模板
```

---

## 10. CI/CD 集成

### 10.1 退出码约定

通过命令行参数启动，退出码表示整体测试是否通过：

| 退出码 | 含义 |
|---|---|
| `0` | 所有执行轮次成功率 ≥ 阈值（默认 95%） |
| `1` | 低于阈值或发生严重错误 |

### 10.2 Jenkins Pipeline

#### 10.2.1 前置准备

将代码上传至私有 Git 仓库（如 GitLab / Gitea / 自建 Git 服务器）。

#### 10.2.2 Jenkinsfile

按照测试流程准备好 `Jenkinsfile` 文件，放置在项目根目录。

#### 10.2.3 Pipeline 流程示意

```
Checkout (拉取代码)
  → Setup VirtualEnv (创建虚拟环境 + 安装依赖)
    → Run API Tests (执行测试)
      → Post (归档报告 → 发布 HTML → 清理工作区)
```

#### 10.2.4 Jenkins 任务创建步骤

1. Jenkins 首页 → **New Item** → 输入任务名称，选择 **Pipeline**
2. Pipeline 配置页 → Pipeline 区域：
   - **Definition**: `Pipeline Script from SCM`
   - **SCM**: `Git`
   - **Repository URL**: `git@your-private-git-server:team/auto_test_framework.git`
   - **Credentials**: 选择已配置的 Git 凭据
   - **Branches to build**: `*/main`
   - **Script Path**: `Jenkinsfile`
3. 保存，点击 **Build Now** 即可触发
