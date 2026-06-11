## ADDED Requirements

### Requirement: 响应变量提取
系统 SHALL 支持 6 种提取方式：`jsonpath`（JSONPath 表达式）、`regex`（正则表达式，可选 `group` 默认 1）、`header`（Header 名称）、`status_code`（HTTP 状态码）、`cookie`（Cookie 名称）、`html`（CSS 选择器，可选 `attribute`/`multiple`）。每条提取规则包含 `name`、`type`、`expression` 字段。

#### Scenario: 从 JSON 响应提取 token
- **WHEN** 接口设置 `extract: [{name: token, type: jsonpath, expression: "$.data.token"}]`，响应为 `{"data":{"token":"abc123"}}`
- **THEN** 变量 `token` 存储为 `"abc123"`，注入到用户变量池

#### Scenario: 从 HTML 提取 CSRF token
- **WHEN** 接口设置 `extract: [{name: csrf, type: html, selector: "input[name=_csrf]", attribute: "value"}]`，HTML 含 `<input name=_csrf value="abc123">`
- **THEN** 变量 `csrf` 存储为 `"abc123"`

#### Scenario: HTML 多元素提取
- **WHEN** 设置 `type: html, selector: "li.item", attribute: "text", multiple: true`，HTML 含 3 个 `<li class="item">A</li>`
- **THEN** 变量存储为 `["A", "B", "C"]` 列表，可配合 `|random` 随机取值

#### Scenario: 提取 Cookie 用于后续步骤
- **WHEN** 步骤 A 设置 `extract: [{name: sid, type: cookie, expression: "JSESSIONID"}]`，响应头含 `Set-Cookie: JSESSIONID=xyz`
- **THEN** 变量 `sid` 存储为 `"xyz"`，后续步骤可通过 `{{step_A.sid}}` 引用

### Requirement: `{{...}}` 占位符解析
系统 SHALL 在每次 repeat 执行前解析所有 `{{...}}` 占位符，查找顺序：当前步骤 `params` → 用户变量池（is_login 提升 + CSV 注入 + globals 注入）。带前缀 `{{step_id.var_name}}` 直接引用指定步骤的变量。

#### Scenario: 跨步骤变量引用
- **WHEN** 步骤 B 的 `params` 包含 `token: "{{step_A.token}}"`，步骤 A 已提取 `token: "abc123"`
- **THEN** 步骤 B 执行时 `token` 为 `"abc123"`

### Requirement: `{{dict_key.sub_key}}` dict 子键引用
系统 SHALL 支持 `{{xxx.yyy}}` 格式（非 `step_` 前缀），从 `user_variables` 的 dict 类型变量中取值。先查找 `xxx` 键，若其值为 dict 则返回 `xxx[yyy]`。

#### Scenario: 多域名引用
- **WHEN** globals 中有 `base_urls: {payment: "https://payment.api.com"}`，URL 模板为 `{{base_urls.payment}}/api/pay`
- **THEN** 系统将 URL 解析为 `https://payment.api.com/api/pay`

### Requirement: `|random` 修饰符
系统 SHALL 支持 `{{step_id.var_name|random}}` 语法，若变量为列表则随机选一项返回，否则返回原值。作用于空列表时停止该用户执行。

#### Scenario: 随机选取订单 ID
- **WHEN** 变量 `orderIds` 为 `[11, 22, 33]`，使用 `{{step_A.orderIds|random}}`
- **THEN** 每次 repeat 独立从列表中随机返回一个值

### Requirement: 内置变量函数
系统 SHALL 支持 `$now`（`TIMESTAMP`/`DATE`/`DATETIME`）、`$random`（`hex(N)`/`digits(N)`/`string(N)`）、`$sequence`（`<name>` 全局递增）三类内置函数，每次解析生成新值。

#### Scenario: 生成时间戳订单号
- **WHEN** body 中包含 `orderNo: "ORD-{{$now.TIMESTAMP}}-{{$random.digits(4)}}"`
- **THEN** 系统生成如 `ORD-1718096400000-8392` 的动态值

### Requirement: Cookie 自动注入
系统 SHALL 支持 `globals.cookie_auto_inject: true`，启用后自动将本用户所有已提取的 Cookie 注入 httpx Cookie jar，后续请求自动携带。

#### Scenario: 自动 Cookie 传递
- **WHEN** 开启 `cookie_auto_inject: true`，步骤 A 提取 `JSESSIONID`
- **THEN** 步骤 B 的 HTTP 请求自动携带 `Cookie: JSESSIONID=xxx`
