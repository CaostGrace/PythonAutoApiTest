"""自定义异常类"""


class ConfigError(Exception):
    """配置错误：YAML 格式、必填字段缺失、字段冲突等"""
    pass


class StepFailureError(Exception):
    """步骤执行失败：断言失败、HTTP 错误、网络错误等"""
    def __init__(self, message: str, step_id: str = "", interface: str = ""):
        self.step_id = step_id
        self.interface = interface
        super().__init__(message)


class AuthFailureError(Exception):
    """认证失败：登录失败、401 重登失败"""
    def __init__(self, message: str, username: str = ""):
        self.username = username
        super().__init__(message)


class TimeoutError(Exception):
    """超时错误：HTTP 请求超时、用户计划超时"""
    def __init__(self, message: str, timeout_value: float = 0):
        self.timeout_value = timeout_value
        super().__init__(message)


class CircularDependencyError(ConfigError):
    """循环依赖错误"""
    def __init__(self, cycle_path: list[str]):
        self.cycle_path = cycle_path
        cycle_str = " → ".join(cycle_path)
        super().__init__(f"Circular dependency detected: {cycle_str}")
