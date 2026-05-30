from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from agentops_assessment.agent.fake_llm import FakeLLM


@dataclass(frozen=True)
class PlanStep:
    id: str
    tool_name: str
    description: str
    input_template: dict[str, Any] = field(default_factory=dict)


class Planner:
    # 不写死 SKU-001；支持 SKU-001、SKU-ABC、ABC-001、sku_hidden_001 等相近格式
    SKU_PATTERN = re.compile(
        r"\b[A-Z][A-Z0-9]{1,20}[-_][A-Z0-9][A-Z0-9_-]{0,40}\b",
        re.IGNORECASE,
    )

    def __init__(self, llm: FakeLLM | None = None) -> None:
        self.llm = llm or FakeLLM()

    def create_plan(self, prompt: str, context: dict[str, Any] | None = None) -> list[PlanStep]:
        """为业务请求创建确定性工具计划。
            1. 识别 SKU；
            2. 识别是否需要 OA 审批草稿；
            3. 返回确定性的工具调用链。
        """
        context = context if context is not None else {}

        title = str(context.get("title") or "")
        planning_text = f"{title}\n{prompt}".strip()

        self.llm.complete(planning_text)

        sku = self._extract_sku(planning_text, context)
        if not sku:
            raise ValueError("无法从任务标题或提示词中识别 SKU。")

        intent = self._detect_intent(planning_text)

        context["sku"] = sku
        context["business_intent"] = intent

        steps: list[PlanStep] = [
            PlanStep(
                id="get_inventory",
                tool_name="erp.get_inventory",
                description="读取 ERP 库存数据。",
                input_template={"sku": "{sku}"},
            ),
            PlanStep(
                id="get_sales",
                tool_name="bi.get_sales",
                description="读取 BI 销售和预测数据。",
                input_template={"sku": "{sku}"},
            ),
            PlanStep(
                id="search_knowledge",
                tool_name="knowledge.search",
                description="检索库存异常、补货和审批相关规则。",
                input_template={
                    "query": "{sku} inventory anomaly replenishment approval rule 库存 异常 补货 审批 规则",
                    "user_permissions": "{user_permissions}",
                    "top_k": 3,
                },
            ),
            PlanStep(
                id="get_supplier_risk",
                tool_name="supplier.get_risk",
                description="根据 ERP 返回的供应商 ID 查询供应商风险。",
                input_template={"supplier_id": "{inventory.supplier_id}"},
            ),
        ]

        # 只有明确要求“创建/发起/草稿/OA 写入”时才加入 OA 写工具。
        # “生成建议文本”不等于创建 OA 草稿，避免只分析类任务产生写入副作用。
        if intent == "create_approval_draft":
            steps.append(
                PlanStep(
                    id="create_approval_draft",
                    tool_name="oa.create_approval_draft",
                    description="创建 OA 补货审批草稿。",
                    input_template={
                        "sku": "{sku}",
                        "approval_type": "inventory_replenishment",
                        "inventory": "{inventory}",
                        "sales": "{sales}",
                        "supplier_risk": "{supplier_risk}",
                        "knowledge": "{knowledge}",
                    },
                )
            )

        return steps

    def _extract_sku(self, text: str, context: dict[str, Any]) -> str | None:
        context_sku = context.get("sku")
        if isinstance(context_sku, str) and context_sku.strip():
            return context_sku.strip().upper()

        match = self.SKU_PATTERN.search(text)
        if match:
            return match.group(0).upper()

        return None
    def _detect_intent(self, text: str) -> str:
        """确定性解释业务意图。

        解释规则：
        1. 明确否定写入时，优先判定为只分析；
        2. 明确创建/发起/提交审批草稿时，才判定为创建 OA 草稿；
        3. 生成补货建议、审批建议文本，只生成文本建议，不创建 OA 草稿；
        4. 默认采用保守策略：只分析。
        """
        lowered = text.lower()

        analysis_only_markers = [
            "只分析",
            "仅分析",
            "只需要分析",
            "仅需分析",
            "仅做分析",
            "只读分析",
            "不要创建",
            "不创建",
            "无需创建",
            "不要发起",
            "不发起",
            "无需发起",
            "不要生成草稿",
            "不生成草稿",
            "无需草稿",
            "不要写入",
            "不写入",
            "analysis only",
            "read only",
            "readonly",
            "do not create",
            "don't create",
            "without creating",
            "without approval draft",
            "no draft",
            "no approval draft",
            "do not submit",
            "don't submit",
        ]
        if any(marker in lowered for marker in analysis_only_markers):
            return "analysis_only"

        create_draft_markers = [
            "创建审批草稿",
            "创建补货审批草稿",
            "创建 oa 草稿",
            "创建oa草稿",
            "创建审批",
            "发起审批",
            "发起补货审批",
            "新建审批",
            "提交审批",
            "提交补货审批",
            "生成审批草稿",
            "生成 oa 草稿",
            "生成oa草稿",
            "开审批单",
            "创建审批单",
            "create approval draft",
            "create replenishment approval draft",
            "create approval",
            "create replenishment approval",
            "create oa draft",
            "open approval draft",
            "start approval",
            "submit approval",
            "submit replenishment approval",
        ]
        if any(marker in lowered for marker in create_draft_markers):
            return "create_approval_draft"

        recommendation_text_markers = [
            "生成补货建议",
            "生成审批建议",
            "生成审批建议文本",
            "生成补货审批建议",
            "给出补货建议",
            "给出审批建议",
            "补货建议",
            "审批建议",
            "建议文本",
            "推荐补货方案",
            "approval suggestion",
            "approval recommendation",
            "replenishment suggestion",
            "replenishment recommendation",
            "generate recommendation",
            "generate approval suggestion",
            "generate replenishment suggestion",
        ]
        if any(marker in lowered for marker in recommendation_text_markers):
            return "recommendation_text"

        return "analysis_only"