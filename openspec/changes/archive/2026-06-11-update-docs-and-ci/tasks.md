## 1. 更新 README.md

- [x] 1.1 更新项目概述：14 个模块 + 9 大能力
- [x] 1.2 更新快速开始：加密/多域名/HTML 提取示例
- [x] 1.3 更新 CLI 参数表：补齐 `--plan-name`/`--list-plans --json`/`--env`/`--env-overrides`
- [x] 1.4 更新目录结构：新增 `encryptor.py`、`plans/`、`accounts/`、`schemas/`
- [x] 1.5 更新技术栈：`cryptography`、`beautifulsoup4`

## 2. 更新 Jenkinsfile

- [x] 2.1 新增 `PLAN_NAME` 参数
- [x] 2.2 Resolve Plans 阶段输出 `plan_name` 日志
- [x] 2.3 Run Tests 阶段传递 `--plan-name` 参数
