from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

from agentops_assessment.integrations.bi import BIClient
from agentops_assessment.integrations.erp import ERPClient
from agentops_assessment.integrations.exceptions import TransientIntegrationError
from agentops_assessment.integrations.oa import OAClient
from agentops_assessment.integrations.third_party import SupplierRiskClient
from agentops_assessment.rag.search import KnowledgeIndex
from dataclasses import dataclass, field
from agentops_assessment.backend import database
ToolCallable = Callable[[dict[str, Any]], dict[str, Any]]

@dataclass(frozen=True)
class ToolSpec:
    name: str
    required_permissions: tuple[str, ...] = field(default_factory=tuple)
    input_fields: tuple[str, ...] = field(default_factory=tuple)
    output_fields: tuple[str, ...] = field(default_factory=tuple)
    protected_write: bool = False
    description: str = ""

class ToolRegistry:
    TOOL_SPECS: dict[str, ToolSpec] = {
        "erp.get_inventory": ToolSpec(
            name="erp.get_inventory",
            required_permissions=(),
            input_fields=("sku",),
            output_fields=("sku", "warehouse", "current_stock", "safety_stock", "stock_gap", "supplier_id"),
            protected_write=False,
            description="读取 ERP 库存数据。",
        ),
        "bi.get_sales": ToolSpec(
            name="bi.get_sales",
            required_permissions=(),
            input_fields=("sku",),
            output_fields=("sku", "forecast_units_next_14d"),
            protected_write=False,
            description="读取 BI 销售和预测数据。",
        ),
        "knowledge.search": ToolSpec(
            name="knowledge.search",
            required_permissions=("knowledge:read",),
            input_fields=("query", "user_permissions", "top_k"),
            output_fields=("answer", "citations", "filtered_doc_ids"),
            protected_write=False,
            description="检索权限感知的知识库内容。",
        ),
        "supplier.get_risk": ToolSpec(
            name="supplier.get_risk",
            required_permissions=(),
            input_fields=("supplier_id",),
            output_fields=("supplier_id", "risk_level"),
            protected_write=False,
            description="查询供应商风险。",
        ),
        "oa.create_approval_draft": ToolSpec(
            name="oa.create_approval_draft",
            required_permissions=("oa:approval:write",),
            input_fields=("sku", "approval_type", "inventory", "sales", "supplier_risk", "knowledge"),
            output_fields=("approval_draft_id", "status", "approval_type", "required_approver_role"),
            protected_write=True,
            description="创建 OA 审批草稿，属于受保护写操作。",
        ),
    }
    def __init__(self, retry_attempts: int = 1) -> None:
        self.retry_attempts = retry_attempts
        self._tools: dict[str, ToolCallable] = {}
        self.last_call_attempts: dict[str, int] = {}
        self.last_call_errors: dict[str, list[str]] = {}

    def register(self, name: str, func: ToolCallable) -> None:
        self._tools[name] = func

    @classmethod
    def with_default_clients(
        cls,
        fixtures_dir: str | Path = "fixtures",
        retry_attempts: int = 1,
        supplier_fail_first: bool = False,
    ) -> "ToolRegistry":
        registry = cls(retry_attempts=retry_attempts)
        fixtures = Path(fixtures_dir)
        erp = ERPClient(fixtures / "business" / "erp_inventory.json")
        bi = BIClient(fixtures / "business" / "bi_sales.json")
        oa = OAClient(fixtures / "business" / "oa_rules.json")
        supplier = SupplierRiskClient(
            fixtures / "business" / "supplier_risk.json",
            fail_first=supplier_fail_first,
        )
        knowledge = KnowledgeIndex()

        registry.register("erp.get_inventory", lambda args: erp.get_inventory(args["sku"]))
        registry.register("bi.get_sales", lambda args: bi.get_sales(args["sku"]))
        registry.register("oa.create_approval_draft", oa.create_approval_draft)
        registry.register("supplier.get_risk", lambda args: supplier.get_supplier_risk(args["supplier_id"]))
        registry.register(
            "knowledge.search",
            lambda args: knowledge.search(
                args["query"],
                user_permissions=args.get("user_permissions", []),
                top_k=args.get("top_k", 3),
            ),
        )
        return registry

    @classmethod
    def get_spec(cls, tool_name: str) -> ToolSpec:
        if tool_name not in cls.TOOL_SPECS:
            raise KeyError(f"未知工具规格: {tool_name}")
        return cls.TOOL_SPECS[tool_name]

    @classmethod
    def required_permissions_for_tools(cls, tool_names: list[str]) -> list[str]:
        permissions: list[str] = []
        seen: set[str] = set()

        for tool_name in tool_names:
            spec = cls.get_spec(tool_name)
            for permission in spec.required_permissions:
                if permission not in seen:
                    permissions.append(permission)
                    seen.add(permission)

        return permissions

    # 权限推导方法
    @classmethod
    def missing_permissions_for_tools(
        cls,
        tool_names: list[str],
        user_permissions: list[str],
    ) -> list[str]:
        user_permission_set = set(user_permissions)
        return [
            permission
            for permission in cls.required_permissions_for_tools(tool_names)
            if permission not in user_permission_set
        ]

    @classmethod
    def protected_write_tools(cls, tool_names: list[str]) -> list[str]:
        return [
            tool_name
            for tool_name in tool_names
            if cls.get_spec(tool_name).protected_write
        ]

    @classmethod
    def missing_permissions_by_tool(
        cls,
        tool_names: list[str],
        user_permissions: list[str],
    ) -> dict[str, list[str]]:
        user_permission_set = set(user_permissions)
        result: dict[str, list[str]] = {}

        for tool_name in tool_names:
            spec = cls.get_spec(tool_name)
            missing = [
                permission
                for permission in spec.required_permissions
                if permission not in user_permission_set
            ]
            if missing:
                result[tool_name] = missing

        return result

    @classmethod
    def missing_protected_write_permissions(
        cls,
        tool_names: list[str],
        user_permissions: list[str],
    ) -> dict[str, list[str]]:
        missing_by_tool = cls.missing_permissions_by_tool(tool_names, user_permissions)
        return {
            tool_name: missing
            for tool_name, missing in missing_by_tool.items()
            if cls.get_spec(tool_name).protected_write
        }





    def call(self, name: str, args: dict[str, Any]) -> dict[str, Any]:
        if name not in self._tools:
            raise KeyError(f"未知工具: {name}")

        attempts = 0
        last_error: Exception | None = None
        max_attempts = max(1, self.retry_attempts)

        self.last_call_attempts[name] = 0
        self.last_call_errors[name] = []

        for _ in range(max_attempts):
            attempts += 1
            self.last_call_attempts[name] = attempts

            try:
                result = self._tools[name](args)
                return database.sanitize_for_public(result)
            except TransientIntegrationError as exc:
                last_error = exc
                self.last_call_errors[name].append(self._safe_error(exc))
                continue

        if last_error:
            raise last_error

        raise RuntimeError(f"工具失败但没有抛出明确异常: {name}")

    def _safe_error(self, exc: Exception) -> str:
        """返回稳定、可解释、适合 API/event 展示的错误摘要。
        """
        message = str(exc).strip() or exc.__class__.__name__
        message = message.splitlines()[0][:300]

        if isinstance(exc, TransientIntegrationError):
            return f"{exc.__class__.__name__}: transient integration error"

        return f"{exc.__class__.__name__}: {message}"
