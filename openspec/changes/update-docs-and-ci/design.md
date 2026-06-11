## Context

项目已完整实现，需要将 README.md 和 Jenkinsfile 同步到最新状态以反映全部能力。

## Goals

- README.md 覆盖 14 个模块、9 大能力、全量 CLI 参数、新增依赖
- Jenkinsfile 补齐 PLAN_NAME 参数和环境变量注入

## Decisions

无架构级决策。更新策略：基于 `requirements.txt`、`runner.py`、`encryptor.py` 等现有文件内容提取准确信息填入文档。
