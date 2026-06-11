## Why

项目已完整实现 14 个 Python 模块、9 大能力（加密/多域名/HTML提取等），但 README.md 仅覆盖初版功能，Jenkinsfile 缺少新增的 `PLAN_NAME` 参数和加密环境变量注入。需要同步更新以保证文档和 CI 配置与实现一致。

## What Changes

- 更新 `README.md`：完整项目概述、快速开始、CLI 全参数表、目录结构、技术栈（含 cryptography/beautifulsoup4）
- 更新 `Jenkinsfile`：新增 `PLAN_NAME` 参数、`encrypt_methods` 环境变量注入支持、Resolve Plans 阶段输出 `plan_name` 日志

## Capabilities

### New Capabilities

无新增能力（纯文档/CI 更新）

### Modified Capabilities

无修改（纯文档/CI 配置同步）

## Impact

- 更新文件：`README.md`、`Jenkinsfile`
- 代码无变更，仅文档和 CI 配置
