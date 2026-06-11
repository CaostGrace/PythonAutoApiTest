// ============================================================================
// 接口自动化测试框架 — Jenkins Pipeline
// 功能：动态选择测试计划、支持多选、可扩展的阶段式流水线
// 依赖插件：Active Choices (uno-choice) — 可选，用于动态加载计划列表
// ============================================================================

// ─── 参数定义 ────────────────────────────────────────────────────────────────
// 方式 A：静态参数（无需额外插件，适合初期使用）
//   直接将测试计划列表维护在 Jenkinsfile 中
//
// 方式 B：动态参数（需安装 Active Choices 插件，推荐生产使用）
//   通过 Groovy 脚本读取 test_suites.yaml，动态生成选项列表
//
// 当前采用方式 B 的增强版：保留方式 A 作为兜底，优先检测 Active Choices
// ============================================================================

pipeline {
    agent any

    // ─── 构建参数 ────────────────────────────────────────────────────────────
    parameters {
        // --- 测试计划选择（多选） ---
        // 动态选项由 Active Choices 插件渲染；此处作为静态兜底
        extendedChoice(
            name: 'TEST_PLANS',
            description: '选择要执行的测试计划（多选）。不选则执行 test_suites.yaml 中的默认计划。',
            type: 'PT_CHECKBOX',
            value: 'smoke,regression,order_flow,user_flow',
            defaultValue: 'smoke',
            multiSelectDelimiter: ',',
            visibleItemCount: 10
        )

        // --- 并发用户数 ---
        choice(
            name: 'CONCURRENCY',
            description: '每批次并发虚拟用户数',
            choices: ['1', '5', '10', '20', '50', '100']
        )

        // --- 总执行轮次 ---
        string(
            name: 'ROUNDS',
            description: '总执行轮次（默认由 test_suites.yaml 中各计划自行指定）',
            defaultValue: '',
            trim: true
        )

        // --- 成功率阈值 ---
        string(
            name: 'SUCCESS_THRESHOLD',
            description: '成功率阈值（0-100），默认 95',
            defaultValue: '95',
            trim: true
        )

        // --- 日志级别 ---
        choice(
            name: 'LOG_LEVEL',
            description: '日志级别',
            choices: ['INFO', 'DEBUG', 'WARNING']
        )

        // --- 账号文件 ---
        string(
            name: 'ACCOUNTS_FILE',
            description: '账号 CSV 文件路径（默认 ./accounts.csv）',
            defaultValue: './accounts.csv',
            trim: true
        )

        // --- 指定命名计划（test_plans 模式下使用） ---
        string(
            name: 'PLAN_NAME',
            description: '当计划文件使用 test_plans 多命名模式时，指定要执行的具体计划名。留空则使用套件默认值',
            defaultValue: '',
            trim: true
        )

        // --- 报告目录 ---
        string(
            name: 'REPORT_DIR',
            description: '报告输出目录（默认 ./reports）',
            defaultValue: './reports',
            trim: true
        )

        // --- 执行模式 ---
        choice(
            name: 'EXECUTION_MODE',
            description: '多个计划是串行还是并行执行',
            choices: ['sequential', 'parallel']
        )
    }

    // ─── 环境变量 ────────────────────────────────────────────────────────────
    environment {
        VENV_DIR      = '.venv'
        PYTHON_BIN    = "${WORKSPACE}/.venv/bin/python"   // Linux
        // PYTHON_BIN = "${WORKSPACE}/.venv/Scripts/python"  // Windows agent 时使用
        TEST_CONFIG   = 'test_suites.yaml'
        REPORT_ARCHIVE = 'reports-archive'
    }

    // ─── Pipeline 阶段 ───────────────────────────────────────────────────────
    stages {

        // ══════════════════════════════════════════════════════════════════════
        // Stage 1：拉取代码
        // ══════════════════════════════════════════════════════════════════════
        stage('Checkout') {
            steps {
                script {
                    echo "══════════════════════════════════════════"
                    echo "  Stage: Checkout — 拉取测试代码"
                    echo "══════════════════════════════════════════"
                }
                checkout scm

                // 列出关键文件，验证拉取成功
                sh '''
                    echo "--- 关键文件检查 ---"
                    ls -la runner.py || echo "WARN: runner.py not found"
                    ls -la test_suites.yaml || echo "WARN: test_suites.yaml not found"
                    ls -la requirements.txt || echo "WARN: requirements.txt not found"
                    ls -la accounts.csv || echo "WARN: accounts.csv not found"
                '''
            }
        }

        // ══════════════════════════════════════════════════════════════════════
        // Stage 2：解析测试计划（从 test_suites.yaml 读取配置）
        // ══════════════════════════════════════════════════════════════════════
        stage('Resolve Plans') {
            steps {
                script {
                    echo "══════════════════════════════════════════"
                    echo "  Stage: Resolve Plans — 解析测试计划列表"
                    echo "══════════════════════════════════════════"

                    // 读取 test_suites.yaml 获取所有可用计划
                    def suitesConfig = readYaml(file: TEST_CONFIG)
                    def allPlans = suitesConfig.test_suites ?: []

                    // 用户选择的计划
                    def selectedPlans = params.TEST_PLANS.tokenize(',')*.trim()
                    if (selectedPlans.isEmpty()) {
                        // 未选择时取默认计划
                        def defaultPlans = allPlans.findAll { it.enabled == true }
                            .collect { it.name }
                        if (defaultPlans.isEmpty()) {
                            selectedPlans = allPlans.collect { it.name }
                        } else {
                            selectedPlans = defaultPlans
                        }
                    }

                    // 过滤出匹配的计划配置
                    env.RESOLVED_PLANS_JSON = []
                    def resolvedPlans = []
                    selectedPlans.each { planName ->
                        def plan = allPlans.find { it.name == planName }
                        if (plan) {
                            resolvedPlans.add(plan)
                        } else {
                            echo "WARN: 测试计划 '${planName}' 在 test_suites.yaml 中未找到，已跳过"
                        }
                    }

                    if (resolvedPlans.isEmpty()) {
                        error("没有可执行的测试计划，请检查 TEST_PLANS 参数和 test_suites.yaml 配置")
                    }

                    // 将解析后的计划信息存入环境变量（JSON 格式供后续阶段使用）
                    env.RESOLVED_PLANS_JSON = writeJSON(
                        returnText: true,
                        json: resolvedPlans
                    )
                    env.PLAN_COUNT = resolvedPlans.size().toString()

                    echo "--- 已解析的测试计划 (${env.PLAN_COUNT} 个) ---"
                    resolvedPlans.eachWithIndex { plan, idx ->
                        echo "  [${idx + 1}] ${plan.name} → plan=${plan.plan_file ?: 'N/A'}, "
                            + "plan_name=${plan.plan_name ?: '(single)'}, "
                            + "rounds=${plan.rounds ?: 'default'}, "
                            + "concurrency=${plan.concurrency ?: 'default'}"
                    }
                }
            }
        }

        // ══════════════════════════════════════════════════════════════════════
        // Stage 3：搭建虚拟环境 & 安装依赖
        // ══════════════════════════════════════════════════════════════════════
        stage('Setup') {
            steps {
                script {
                    echo "══════════════════════════════════════════"
                    echo "  Stage: Setup — 搭建虚拟环境并安装依赖"
                    echo "══════════════════════════════════════════"
                }

                // 创建虚拟环境（幂等）
                sh '''
                    if [ ! -d "${VENV_DIR}" ]; then
                        echo ">>> 创建 virtualenv ..."
                        python3 -m venv ${VENV_DIR}
                    else
                        echo ">>> virtualenv 已存在，跳过创建"
                    fi
                '''

                // 安装依赖（使用缓存加速）
                sh '''
                    echo ">>> 安装 Python 依赖 ..."
                    ${VENV_DIR}/bin/pip install --upgrade pip --quiet
                    ${VENV_DIR}/bin/pip install -r requirements.txt --quiet
                    echo ">>> 依赖安装完毕"
                '''

                // 输出环境信息
                sh '''
                    echo "--- 环境信息 ---"
                    ${VENV_DIR}/bin/python --version
                    ${VENV_DIR}/bin/pip list | grep -E "httpx|pyyaml|jinja2|jsonpath-ng|tenacity"
                '''
            }
        }

        // ══════════════════════════════════════════════════════════════════════
        // Stage 4：执行测试
        // ══════════════════════════════════════════════════════════════════════
        stage('Run Tests') {
            steps {
                script {
                    echo "══════════════════════════════════════════"
                    echo "  Stage: Run Tests — 执行 API 自动化测试"
                    echo "  模式: ${params.EXECUTION_MODE}"
                    echo "══════════════════════════════════════════"

                    def resolvedPlans = readJSON(text: env.RESOLVED_PLANS_JSON)
                    def executionMode = params.EXECUTION_MODE

                    // 构建每个计划的执行命令
                    def buildCommands = { plan ->
                        def planFile   = plan.plan_file ?: './plan.yaml'
                        def planName   = params.PLAN_NAME ?: plan.plan_name ?: ''
                        def accounts   = plan.accounts_file ?: params.ACCOUNTS_FILE
                        def rounds     = params.ROUNDS ?: plan.rounds?.toString() ?: '1'
                        def concurrency = plan.concurrency?.toString() ?: params.CONCURRENCY
                        def threshold  = plan.success_threshold?.toString() ?: params.SUCCESS_THRESHOLD
                        def reportDir  = "${params.REPORT_DIR}/${plan.name}"

                        def planNameArg = planName ? "--plan-name ${planName}" : ''

                        // 处理 env_overrides：转为环境变量注入
                        // env_overrides 字段为 YAML map，通过 writeJSON 序列化后作为 --env-overrides 参数传递
                        def envOverridesJson = null
                        def envOverridesArg = ''
                        if (plan.env_overrides) {
                            envOverridesJson = writeJSON(returnText: true, json: plan.env_overrides)
                            // 转义 JSON 中的引号，避免 shell 解析出错
                            envOverridesJson = envOverridesJson.replaceAll('"', '\\\\"')
                            envOverridesArg = "--env-overrides \"${envOverridesJson}\""
                        }

                        def cmd = """
                            echo "────────────────────────────────────────────"
                            echo "  执行测试计划: ${plan.name}"
                            echo "  计划文件: ${planFile}"
                            echo "  命名计划: ${planName ?: '(单计划模式)'}"
                            echo "  账号文件: ${accounts}"
                            echo "  轮次: ${rounds}  并发: ${concurrency}  阈值: ${threshold}%"
                            echo "  环境覆盖: ${envOverridesJson ?: '(无)'}"
                            echo "────────────────────────────────────────────"
                            ${VENV_DIR}/bin/python runner.py \\
                                --plan ${planFile} \\
                                ${planNameArg} \\
                                --accounts ${accounts} \\
                                --rounds ${rounds} \\
                                --concurrency ${concurrency} \\
                                --success-threshold ${threshold} \\
                                --log-level ${params.LOG_LEVEL} \\
                                --report-dir ${reportDir} \\
                                ${envOverridesArg}
                            EXIT_CODE=\$?
                            if [ \$EXIT_CODE -ne 0 ]; then
                                echo "!! 计划 ${plan.name} 执行失败 (exit=\$EXIT_CODE)"
                                # 串行模式下立即退出，并行模式下记录失败
                                if [ "${executionMode}" = "sequential" ]; then
                                    exit \$EXIT_CODE
                                else
                                    touch ${reportDir}/.FAILED
                                fi
                            else
                                echo "√ 计划 ${plan.name} 执行通过"
                            fi
                        """
                        return cmd
                    }

                    // 根据执行模式分发
                    if (executionMode == 'parallel') {
                        // 并行执行（每个计划独立设置 report-dir）
                        def parallelStages = [:]
                        resolvedPlans.each { plan ->
                            parallelStages[plan.name] = {
                                sh buildCommands(plan)
                            }
                        }
                        parallel parallelStages

                        // 并行结束后检查是否有失败
                        resolvedPlans.each { plan ->
                            def reportDir = "${params.REPORT_DIR}/${plan.name}"
                            if (fileExists("${reportDir}/.FAILED")) {
                                error("计划 '${plan.name}' 执行失败，详见报告")
                            }
                        }
                    } else {
                        // 串行执行（默认）
                        resolvedPlans.each { plan ->
                            sh buildCommands(plan)
                        }
                    }
                }
            }
        }

        // ══════════════════════════════════════════════════════════════════════
        // Stage 5：生成聚合报告（可选扩展）
        // ══════════════════════════════════════════════════════════════════════
        stage('Aggregate Report') {
            steps {
                script {
                    echo "══════════════════════════════════════════"
                    echo "  Stage: Aggregate Report — 生成聚合报告"
                    echo "══════════════════════════════════════════"

                    def resolvedPlans = readJSON(text: env.RESOLVED_PLANS_JSON)

                    // 将各计划报告集中归档
                    sh """
                        echo ">>> 汇总各计划报告 ..."
                        mkdir -p ${REPORT_ARCHIVE}
                        for plan_dir in \$(ls -d ${params.REPORT_DIR}/*/ 2>/dev/null); do
                            plan_name=\$(basename \$plan_dir)
                            if [ -f "\$plan_dir/report.json" ]; then
                                cp \$plan_dir/report.json ${REPORT_ARCHIVE}/report_\${plan_name}.json
                                echo "  √ 已归档 \$plan_name/report.json"
                            fi
                            if [ -f "\$plan_dir/report.html" ]; then
                                cp \$plan_dir/report.html ${REPORT_ARCHIVE}/report_\${plan_name}.html
                                echo "  √ 已归档 \$plan_name/report.html"
                            fi
                        done
                    """

                    echo ">>> 报告汇总完成: ${REPORT_ARCHIVE}/"
                }
            }
        }
    }

    // ─── 后置操作 ────────────────────────────────────────────────────────────
    post {
        // --- 始终执行：归档产物 ---
        always {
            script {
                echo "══════════════════════════════════════════"
                echo "  Post: 归档构建产物"
                echo "══════════════════════════════════════════"

                // 归档 JSON 报告（CI 解析用）
                archiveArtifacts artifacts: "${REPORT_ARCHIVE}/**/*.json", fingerprint: true

                // 归档 HTML 报告（人工查看用）
                archiveArtifacts artifacts: "${REPORT_ARCHIVE}/**/*.html", fingerprint: true

                // 归档原始报告目录（保留完整文件）
                archiveArtifacts artifacts: "${params.REPORT_DIR}/**/*", fingerprint: true, allowEmptyArchive: true

                // 归档日志
                archiveArtifacts artifacts: "${params.REPORT_DIR}/**/*.log", fingerprint: true, allowEmptyArchive: true
            }

            // 发布 HTML 报告（需安装 HTML Publisher 插件）
            publishHTML([
                allowMissing: false,
                alwaysLinkToLastBuild: true,
                keepAll: true,
                reportDir: REPORT_ARCHIVE,
                reportFiles: '*.html',
                reportName: 'API Test Reports'
            ])

            // 清理工作区（可选，节省磁盘空间）
            cleanWs(
                cleanWhenAborted: true,
                cleanWhenFailure: true,
                cleanWhenNotBuilt: true,
                cleanWhenSuccess: true,
                deleteDirs: true,
                patterns: [
                    [pattern: "${VENV_DIR}/", type: 'INCLUDE']
                ]
            )
        }

        // --- 测试通过时 ---
        success {
            echo "═══ 所有测试计划通过 ✅ ═══"
        }

        // --- 测试失败时 ---
        failure {
            echo "═══ 测试未通过 ❌，请查看报告 ═══"
            // 可在此扩展通知逻辑（钉钉/企业微信/邮件）
        }
    }
}


// ============================================================================
// ─── 辅助函数（可扩展）────────────────────────────────────────────────────────
// ============================================================================

/**
 * 动态生成测试计划选项列表（Active Choices 插件专用）
 *
 * 使用方式：在 Jenkins Job 配置中，为 TEST_PLANS 参数添加
 * "Active Choices Reactive Parameter"，Groovy Script 引用以下函数。
 *
 * 将此脚本内容粘贴到 Active Choices 的 Groovy Script 框中即可动态加载选项。
 */
def dynamicPlanChoices() {
    // 仅 Active Choices 插件上下文中可用，此处为文档参考
    /*
    import groovy.yaml.YamlSlurper

    def config = readFileFromWorkspace('test_suites.yaml')
    def yaml = new YamlSlurper().parseText(config)
    def plans = []

    yaml.test_suites.each { suite ->
        def enabled = suite.enabled != false
        def label = enabled ? suite.name : "${suite.name} [已禁用]"
        plans.add(label)
    }

    return plans
    */
}
