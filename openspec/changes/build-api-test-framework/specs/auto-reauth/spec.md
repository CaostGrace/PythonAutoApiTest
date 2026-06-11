## ADDED Requirements

### Requirement: 401 自动重登
系统 SHALL 在任意接口返回 HTTP 401 时自动触发重登流程：使用原账号密码重新执行登录接口，获取新 token 后重试当前失败的接口。重登专用重试 1 次，不计入步骤 `retry` 额度。

#### Scenario: 401 自动恢复
- **WHEN** 步骤 B 返回 401，`retry_on_auth_failure: true`
- **THEN** 系统自动调用登录接口重新登录，成功后用新 token 重试步骤 B。若重试成功，步骤 B 标记为通过

### Requirement: 重登失败降级
系统 SHALL 在自动重登失败或重试仍然失败时，若仍有 `retry` 剩余次数，继续走普通 retry 逻辑；否则标记该用户本轮失败。401 响应不直接丢弃账号（账号仍可回收）。

#### Scenario: 重登后仍 401
- **WHEN** 自动重登录成功但步骤重试仍 401，`retry: 2`
- **THEN** 继续走 retry 重试（含首次已消耗的重登专用 1 次），若全部耗尽标记用户失败，账号正常回收

### Requirement: 登录专用重试
系统 SHALL 支持接口配置 `login_retry`，仅 `is_login: true` 时生效。登录失败走独立重试次数，与步骤级 `retry` 和 `retry_on_auth_failure` 无关联。耗尽后登录失败直接丢弃账号。

#### Scenario: 登录重试耗尽
- **WHEN** 登录接口 `login_retry: 2`，两次登录均失败
- **THEN** 该账号进入 `discarded` 状态，本用户本轮终止，后续步骤不执行

### Requirement: 固定重试延迟
系统 SHALL 在步骤级 `retry` 和 `login_retry` 重试之间固定等待 `retry_delay` 秒（默认 1 秒）。

#### Scenario: 重试固定间隔
- **WHEN** `retry: 2, retry_delay: 3`
- **THEN** 首次调用失败后等 3 秒再重试，每次重试间隔固定 3 秒
