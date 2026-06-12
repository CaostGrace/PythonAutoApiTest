"""配置加载与编译期校验"""

import yaml
import logging
import re
from pathlib import Path
from typing import Any

from exceptions import ConfigError, CircularDependencyError

logger = logging.getLogger(__name__)

# ─── YAML 加载 ────────────────────────────────────────────────────────────────


def load_plan(plan_path: str | Path) -> dict:
    """加载测试计划 YAML 文件"""
    path = Path(plan_path)
    if not path.exists():
        raise ConfigError(f"Plan file not found: {path}")
    with open(path, "r", encoding="utf-8") as f:
        data = yaml.safe_load(f)
    if not isinstance(data, dict):
        raise ConfigError(f"Invalid YAML: expected a mapping, got {type(data).__name__}")
    return data


# ─── 字段校验 ──────────────────────────────────────────────────────────────────


def validate_plan_structure(data: dict) -> None:
    """校验顶层必需字段"""
    if "globals" not in data:
        raise ConfigError("Missing required top-level field: 'globals'")
    if "interfaces" not in data:
        raise ConfigError("Missing required top-level field: 'interfaces'")

    has_test_plan = "test_plan" in data
    has_test_plans = "test_plans" in data

    if has_test_plan and has_test_plans:
        raise ConfigError("'test_plan' and 'test_plans' are mutually exclusive")
    if not has_test_plan and not has_test_plans:
        raise ConfigError("Missing test plan: define either 'test_plan' or 'test_plans'")


# ─── 接口校验 ──────────────────────────────────────────────────────────────────


def get_interface_names(interfaces: list[dict]) -> set[str]:
    """获取已定义的接口名称集合"""
    names = set()
    for iface in interfaces:
        name = iface.get("name")
        if not name:
            raise ConfigError("Every interface must have a 'name' field")
        if name in names:
            raise ConfigError(f"Duplicate interface name: '{name}'")
        names.add(name)
    return names


def validate_interface_references(
    steps: list[dict], interface_names: set[str], plan_name: str = ""
) -> None:
    """校验所有步骤引用的接口是否已定义"""
    prefix = f"[{plan_name}] " if plan_name else ""
    for step in steps:
        interface = step.get("interface", "")
        if interface not in interface_names:
            raise ConfigError(
                f"{prefix}Step '{step.get('id', '?')}' references undefined interface: '{interface}'"
            )


# ─── 解析占位符 ────────────────────────────────────────────────────────────────

_REF_PATTERN = re.compile(r"\{\{(step_\w+)\.(\w+)(?:\|random)?\}\}")


def extract_step_dependencies(steps: list[dict]) -> dict[str, set[str]]:
    """提取步骤间的依赖关系（返回 {step_id: {depended_step_ids}}）"""
    dependencies: dict[str, set[str]] = {}
    for step in steps:
        sid = step.get("id", "")
        if not sid:
            raise ConfigError("Every step must have an 'id' field")
        deps: set[str] = set()

        # 在每个可含占位符的字段中搜索 {{step_id.var_name}}
        for key in ("params", "headers", "body"):
            value = step.get(key)
            if isinstance(value, dict):
                for v in value.values():
                    deps |= _extract_refs_from_value(v)
            elif isinstance(value, str):
                deps |= _extract_refs_from_value(value)
            elif isinstance(value, list):
                for item in value:
                    if isinstance(item, str):
                        deps |= _extract_refs_from_value(item)

        dependencies[sid] = deps
    return dependencies


def _extract_refs_from_value(value: str) -> set[str]:
    return {m.group(1) for m in _REF_PATTERN.finditer(str(value))}


# ─── 循环依赖检测（Kahn 拓扑排序）────────────────────────────────────────────


def detect_circular_dependency(steps: list[dict]) -> None:
    """检测测试计划中是否存在循环依赖"""
    deps = extract_step_dependencies(steps)

    # 构建入度表
    in_degree: dict[str, int] = {}
    adj: dict[str, set[str]] = {}
    all_nodes = set(deps.keys())

    for node in all_nodes:
        in_degree[node] = 0
        adj[node] = set()

    for node, depended in deps.items():
        for dep in depended:
            if dep in all_nodes:
                adj[dep].add(node)
                in_degree[node] = in_degree.get(node, 0) + 1

    # Kahn 算法
    queue = [n for n in all_nodes if in_degree[n] == 0]
    sorted_nodes: list[str] = []

    while queue:
        node = queue.pop(0)
        sorted_nodes.append(node)
        for neighbor in adj.get(node, set()):
            in_degree[neighbor] -= 1
            if in_degree[neighbor] == 0:
                queue.append(neighbor)

    if len(sorted_nodes) != len(all_nodes):
        # 存在环，找出环路径
        remaining = all_nodes - set(sorted_nodes)
        cycle_path = _find_cycle(list(remaining)[0], deps, all_nodes)
        raise CircularDependencyError(cycle_path)


def _find_cycle(start: str, deps: dict[str, set[str]], all_nodes: set[str]) -> list[str]:
    """在剩余节点中找出一条环路径"""
    visited: set[str] = set()
    path: list[str] = []
    stack = [(start, [start])]

    while stack:
        node, current_path = stack.pop()
        if node in visited:
            continue
        visited.add(node)
        for dep in deps.get(node, set()):
            if dep not in all_nodes:
                continue
            if dep == start:
                current_path.append(dep)
                return current_path
            if dep not in visited:
                stack.append((dep, current_path + [dep]))
    return [start]  # fallback


# ─── 计划解析 ──────────────────────────────────────────────────────────────────


def resolve_plan_name(data: dict, plan_name: str | None = None) -> tuple[str, list[dict]]:
    """解析要执行的计划名称和步骤列表"""
    if "test_plan" in data:
        steps = data["test_plan"]
        return "default", steps

    # test_plans 模式
    test_plans = data["test_plans"]
    available = list(test_plans.keys())

    if plan_name:
        if plan_name not in test_plans:
            raise ConfigError(
                f"Plan '{plan_name}' not found. Available: {', '.join(available)}"
            )
        return plan_name, test_plans[plan_name]

    # 未指定，取第一个
    first = available[0]
    logger.info(f"No --plan-name specified, using '{first}'")
    return first, test_plans[first]


def _collect_available_plans(data: dict) -> list[dict]:
    """从原始 YAML 数据中收集所有可用计划摘要"""
    if "test_plan" in data:
        return [{"name": "default", "steps": len(data["test_plan"])}]
    elif "test_plans" in data:
        test_plans = data["test_plans"]
        return [
            {"name": name, "steps": len(steps)}
            for name, steps in test_plans.items()
        ]
    return []


def list_plans(data: dict, as_json: bool = False) -> str | dict:
    """列出所有可用计划

    支持两种输入：
    - 原始 YAML 数据（含 test_plan / test_plans 顶层键）
    - load_config() 处理后的数据（含 available_plans）
    """
    if "available_plans" in data:
        # load_config() 处理后的数据格式
        plan_info = data["available_plans"]
    elif "test_plan" in data:
        plan_info = [{"name": "default", "steps": len(data["test_plan"])}]
    elif "test_plans" in data:
        test_plans = data["test_plans"]
        plan_info = [
            {"name": name, "steps": len(steps)}
            for name, steps in test_plans.items()
        ]
    else:
        plan_info = []

    if as_json:
        return {"plans": plan_info, "total": len(plan_info)}

    lines = ["Available test plans:"]
    for i, p in enumerate(plan_info, 1):
        lines.append(f"  [{i}] {p['name']}  ({p['steps']} steps)")
    return "\n".join(lines)


# ─── 环境覆盖 ──────────────────────────────────────────────────────────────────


def apply_env_overrides(
    globals_dict: dict,
    env_kv_pairs: list[str] | None = None,
    env_overrides_json: dict | None = None,
) -> dict:
    """应用环境覆盖到 globals

    优先级：--env CLI > env_overrides JSON > globals 文件值
    """
    result = dict(globals_dict)

    # env_overrides JSON（来自 test_suites.yaml）
    if env_overrides_json:
        for key, value in env_overrides_json.items():
            if key in result:
                result[key] = value
                logger.debug(f"env_overrides: {key} = {value}")

    # --env key=value CLI（最高优先级）
    if env_kv_pairs:
        for pair in env_kv_pairs:
            if "=" not in pair:
                logger.warning(f"Ignoring invalid --env format: '{pair}', expected key=value")
                continue
            key, value = pair.split("=", 1)
            if key in result:
                result[key] = _cast_value(value, result[key])
                logger.debug(f"--env: {key} = {value}")

    return result


def _cast_value(value_str: str, existing: Any) -> Any:
    """将字符串值转换为与已存在值匹配的类型"""
    if isinstance(existing, bool):
        return value_str.lower() in ("true", "1", "yes")
    if isinstance(existing, int):
        try:
            return int(value_str)
        except ValueError:
            pass
    if isinstance(existing, float):
        try:
            return float(value_str)
        except ValueError:
            pass
    return value_str


# ─── 配置加载主入口 ────────────────────────────────────────────────────────────


def load_config(
    plan_path: str,
    plan_name: str | None = None,
    env_kv_pairs: list[str] | None = None,
    env_overrides_json: dict | None = None,
) -> dict:
    """加载并校验完整配置

    Returns:
        dict with keys: globals, interfaces, custom_assertions, plan_name, steps
    """
    data = load_plan(plan_path)
    validate_plan_structure(data)

    # 环境覆盖
    globals_dict = apply_env_overrides(data["globals"], env_kv_pairs, env_overrides_json)
    data["globals"] = globals_dict

    # 接口校验
    interfaces = data.get("interfaces", [])
    interface_names = get_interface_names(interfaces)

    # 断言注册表
    custom_assertions = data.get("custom_assertions", [])

    # 加密方法注册表
    encrypt_methods = data.get("encrypt_methods", [])

    # 计划解析
    resolved_name, steps = resolve_plan_name(data, plan_name)

    # 收集所有可用计划信息（供 --list-plans 使用）
    available_plans = _collect_available_plans(data)

    # 编译期校验
    validate_interface_references(steps, interface_names, resolved_name)
    detect_circular_dependency(steps)

    logger.info(f"Plan '{resolved_name}' loaded: {len(steps)} steps, {len(interfaces)} interfaces")

    return {
        "globals": globals_dict,
        "interfaces": interfaces,
        "custom_assertions": custom_assertions,
        "encrypt_methods": encrypt_methods,
        "plan_name": resolved_name,
        "steps": steps,
        "available_plans": available_plans,
    }
