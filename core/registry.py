"""工具注册中心（TASK-007）。

设计要点：
1. 注册表本身就是**显式白名单**：只有被显式 register 的 ToolSpec 可被执行，
   任何“按名称导入模块并调用任意函数”的路径都不存在；
2. ToolSpec 必须提供名称、用途、风险等级、handler 与参数声明；
3. 重复名称、空名称、非法风险等级、非可调用 handler 一律拒绝；
4. 查询不存在的工具时抛出可识别的 ToolNotFoundError。

本模块不导入任何业务代码，也不执行任何工具。
"""

import re
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Literal

# 风险等级：
# - read：只读，可直接执行；
# - write：写入，当前阶段拒绝直接执行，等待后续人工审批（TASK-010）；
# - destructive：删除或不可逆操作，当前阶段拒绝直接执行。
RiskLevel = Literal["read", "write", "destructive"]

_ALLOWED_RISK_LEVELS = {"read", "write", "destructive"}

# 工具名只允许字母、数字、下划线和点，禁止空白、路径分隔符等
_TOOL_NAME_PATTERN = re.compile(r"^[A-Za-z_][A-Za-z0-9_.]*$")


class ToolRegistryError(Exception):
    """工具注册相关错误的基类。"""


class InvalidToolSpecError(ToolRegistryError, ValueError):
    """ToolSpec 本身不合法（空名称、非法风险等级、handler 不可调用等）。"""


class DuplicateToolError(ToolRegistryError, ValueError):
    """重复注册同名工具。"""


class ToolNotFoundError(ToolRegistryError, LookupError):
    """查询或执行了未注册的工具。"""


@dataclass(frozen=True)
class ToolSpec:
    """一个工具的完整描述。

    参数：
    - name：工具名称，注册表内的唯一标识；
    - description：工具用途，供后续 LLM 选择工具时阅读；
    - handler：实际执行函数；
    - risk_level：风险等级，默认 read；
    - required_args：必填参数名，按声明顺序以位置参数传给 handler；
    - optional_args：可选参数名，存在时以关键字参数传给 handler。

    为什么必填参数用位置参数传递：
    现有三个工具的函数签名都是 query_xxx(question)，历史调用方式为
    tool(question)。保持位置传递可以做到零行为差异，也不会破坏已有的
    依赖注入测试；可选参数走关键字参数，便于后续扩展多参数工具。
    """

    name: str
    description: str
    handler: Callable[..., dict]
    risk_level: RiskLevel = "read"
    required_args: tuple[str, ...] = field(default_factory=tuple)
    optional_args: tuple[str, ...] = field(default_factory=tuple)

    def __post_init__(self) -> None:
        if not isinstance(self.name, str) or not self.name.strip():
            raise InvalidToolSpecError("工具名称不能为空")

        if not _TOOL_NAME_PATTERN.match(self.name):
            raise InvalidToolSpecError(
                f"工具名称不合法：{self.name}"
                "（只允许字母、数字、下划线和点，且不能以数字开头）"
            )

        if not isinstance(self.description, str) or not self.description.strip():
            raise InvalidToolSpecError(f"工具 {self.name} 缺少用途描述")

        if not callable(self.handler):
            raise InvalidToolSpecError(f"工具 {self.name} 的 handler 不可调用")

        if self.risk_level not in _ALLOWED_RISK_LEVELS:
            raise InvalidToolSpecError(
                f"工具 {self.name} 的风险等级不合法：{self.risk_level}"
            )

        required = self._validate_arg_names(self.required_args, "required_args")
        optional = self._validate_arg_names(self.optional_args, "optional_args")

        if set(required) & set(optional):
            raise InvalidToolSpecError(
                f"工具 {self.name} 的参数不能同时是必填和可选："
                f"{sorted(set(required) & set(optional))}"
            )

    def _validate_arg_names(
        self,
        args: tuple[str, ...],
        label: str,
    ) -> tuple[str, ...]:
        if not isinstance(args, tuple):
            raise InvalidToolSpecError(
                f"工具 {self.name} 的 {label} 必须是元组"
            )

        for arg in args:
            if not isinstance(arg, str) or not arg.isidentifier():
                raise InvalidToolSpecError(
                    f"工具 {self.name} 的 {label} 含非法参数名：{arg!r}"
                )

        if len(set(args)) != len(args):
            raise InvalidToolSpecError(
                f"工具 {self.name} 的 {label} 存在重复参数名"
            )

        return args


class ToolRegistry:
    """显式白名单式工具注册中心。"""

    def __init__(self) -> None:
        self._tools: dict[str, ToolSpec] = {}

    def register(self, spec: ToolSpec) -> ToolSpec:
        """注册一个工具；重复注册同名工具会被拒绝。"""

        if not isinstance(spec, ToolSpec):
            raise InvalidToolSpecError("只能注册 ToolSpec 实例")

        if spec.name in self._tools:
            raise DuplicateToolError(f"工具已注册，不能重复注册：{spec.name}")

        self._tools[spec.name] = spec
        return spec

    def get(self, name: str) -> ToolSpec:
        """按名称查询工具；不存在时抛出 ToolNotFoundError。"""

        if not isinstance(name, str) or not name:
            raise ToolNotFoundError("工具名称必须是非空字符串")

        spec = self._tools.get(name)
        if spec is None:
            raise ToolNotFoundError(f"未注册的工具：{name}")

        return spec

    def has(self, name: str) -> bool:
        """判断工具是否已注册。"""

        return isinstance(name, str) and name in self._tools

    def list_tools(self) -> list[ToolSpec]:
        """按名称排序返回全部已注册工具。"""

        return [self._tools[name] for name in sorted(self._tools)]

    def __len__(self) -> int:
        return len(self._tools)


__all__ = [
    "DuplicateToolError",
    "InvalidToolSpecError",
    "RiskLevel",
    "ToolNotFoundError",
    "ToolRegistry",
    "ToolRegistryError",
    "ToolSpec",
]
