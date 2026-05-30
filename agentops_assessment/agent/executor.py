from __future__ import annotations

from typing import Any

from agentops_assessment.agent.planner import PlanStep
from agentops_assessment.agent.state import InMemoryRunStateStore, RunState, StepState
from agentops_assessment.agent.tools import ToolRegistry
from agentops_assessment.backend import database

class Executor:
    def __init__(
        self,
        registry: ToolRegistry,
        state_store: InMemoryRunStateStore | None = None,
    ) -> None:
        self.registry = registry
        self.state_store = state_store or InMemoryRunStateStore()

    def _recommended_action_for_intent(
        self,
        business_intent: str,
        has_approval_draft: bool,
    ) -> str:
        """根据确定性意图返回推荐动作。

        保持 recommended_action 这个旧字段不变，只调整它的标准值。
        """
        if has_approval_draft:
            return "create_replenishment_approval"

        if business_intent == "create_approval_draft":
            # 理论上该意图应有 approval_draft_id；如果没有，说明后续权限或工具失败逻辑会接管。
            return "create_replenishment_approval"

        if business_intent == "recommendation_text":
            return "generate_replenishment_recommendation"

        return "analyze_inventory_anomaly"

    def _intent_explanation(self, business_intent: str) -> str:
        if business_intent == "create_approval_draft":
            return "用户明确要求创建或发起审批草稿，因此计划包含 OA 审批草稿工具。"

        if business_intent == "recommendation_text":
            return "用户要求生成补货或审批建议文本，但未明确要求创建 OA 草稿，因此仅生成建议，不执行 OA 写入。"

        return "用户仅要求分析或未明确要求写入操作，因此执行只读分析，不创建 OA 草稿。"

    def _build_recommendation_text(
        self,
        intent: str,
        inventory: dict[str, Any],
        sales: dict[str, Any],
        supplier: dict[str, Any],
    ) -> str | None:
        """生成简短建议文本。

        P0 阶段使用确定性模板，不依赖外部 LLM。
        """
        if intent not in {"recommendation_text", "create_approval_draft"}:
            return None

        sku = inventory.get("sku", "UNKNOWN")
        stock_gap = inventory.get("stock_gap")
        forecast = sales.get("forecast_units_next_14d")
        risk_level = supplier.get("risk_level", "unknown")

        parts = [f"建议关注 {sku} 的库存异常。"]

        if stock_gap is not None:
            parts.append(f"当前库存缺口为 {stock_gap}。")

        if forecast is not None:
            parts.append(f"未来 14 天预测需求为 {forecast}。")

        parts.append(f"供应商风险等级为 {risk_level}。")

        if intent == "create_approval_draft":
            parts.append("建议创建补货审批草稿，并由运营负责人复核。")
        else:
            parts.append("建议先生成补货审批建议文本，暂不创建 OA 审批草稿。")

        return "".join(parts)

    def execute(
        self,
        run_id: str,
        plan: list[PlanStep],
        context: dict[str, Any],
    ) -> RunState:
        """执行计划并持久化步骤状态。
            - 顺序执行 Planner 给出的工具链；
            - 每个工具调用落库为 tool.call 事件；
            - 成功时汇总 ERP、BI、RAG、供应商风险和 OA 输出；
            - 失败时记录失败步骤并抛出可解释异常。
        TODO(candidate/P0): 实现可恢复的多步骤执行、工具入参渲染、
        步骤事件持久化、错误处理和最终业务结果汇总。
        """
        state = RunState(
            run_id=run_id,
            status="running",
            steps=[
                StepState(
                    step_id=step.id,
                    tool_name=step.tool_name,
                    status="pending",
                )
                for step in plan
            ],
        )
        self.state_store.save(state)

        outputs_by_tool: dict[str, dict[str, Any]] = {}
        outputs_by_step: dict[str, dict[str, Any]] = {}

        for index, step in enumerate(plan):
            step_state = state.steps[index]
            step_state.status = "running"
            self.state_store.save(state)

            args = self._render_args(
                step.input_template,
                context=context,
                outputs_by_tool=outputs_by_tool,
                outputs_by_step=outputs_by_step,
            )
            # 权限检查
            self._assert_tool_allowed(
                run_id=run_id,
                context=context,
                step=step,
                args=args,
            )
            try:
                output = self.registry.call(step.tool_name, args)

                outputs_by_tool[step.tool_name] = output
                outputs_by_step[step.id] = output

                step_state.status = "completed"
                step_state.output = self._sanitize(output)

                self._record_tool_event(
                    run_id=run_id,
                    context=context,
                    step=step,
                    status="completed",
                    args=args,
                    output=output,
                )

                self.state_store.save(state)

            except Exception as exc:
                error = self._safe_error(exc)

                step_state.status = "failed"
                step_state.error = error

                self._record_tool_event(
                    run_id=run_id,
                    context=context,
                    step=step,
                    status="failed",
                    args=args,
                    error=error,
                )

                state.status = "failed"
                self.state_store.save(state)
                raise RuntimeError(f"{step.tool_name} 调用失败: {error}") from exc

        state.status = "completed"
        state.result = self._build_business_result(context, outputs_by_tool)
        self.state_store.save(state)
        return state

    def _render_args(
            self,
            template: dict[str, Any],
            context: dict[str, Any],
            outputs_by_tool: dict[str, dict[str, Any]],
            outputs_by_step: dict[str, dict[str, Any]],
    ) -> dict[str, Any]:
        return {
            key: self._render_value(value, context, outputs_by_tool, outputs_by_step)
            for key, value in template.items()
        }

    def _render_value(
            self,
            value: Any,
            context: dict[str, Any],
            outputs_by_tool: dict[str, dict[str, Any]],
            outputs_by_step: dict[str, dict[str, Any]],
    ) -> Any:
        if isinstance(value, dict):
            return {
                key: self._render_value(item, context, outputs_by_tool, outputs_by_step)
                for key, item in value.items()
            }

        if isinstance(value, list):
            return [
                self._render_value(item, context, outputs_by_tool, outputs_by_step)
                for item in value
            ]

        if not isinstance(value, str):
            return value

        inventory = outputs_by_tool.get("erp.get_inventory", {})
        sales = outputs_by_tool.get("bi.get_sales", {})
        knowledge = outputs_by_tool.get("knowledge.search", {})
        supplier_risk = outputs_by_tool.get("supplier.get_risk", {})

        exact_refs = {
            "{sku}": context.get("sku"),
            "{user_permissions}": context.get("user_permissions", []),
            "{inventory}": inventory,
            "{inventory.supplier_id}": inventory.get("supplier_id"),
            "{sales}": sales,
            "{knowledge}": knowledge,
            "{supplier_risk}": supplier_risk,
        }

        if value in exact_refs:
            return exact_refs[value]

        if "{sku}" in value:
            return value.replace("{sku}", str(context.get("sku", "")))

        return value

    def _build_business_result(
        self,
        context: dict[str, Any],
        outputs_by_tool: dict[str, dict[str, Any]],
    ) -> dict[str, Any]:
        inventory = outputs_by_tool.get("erp.get_inventory", {})
        sales = outputs_by_tool.get("bi.get_sales", {})
        knowledge = outputs_by_tool.get("knowledge.search", {})
        supplier = outputs_by_tool.get("supplier.get_risk", {})
        approval = outputs_by_tool.get("oa.create_approval_draft", {})

        business_intent = context.get("business_intent", "analysis_only")

        recommended_action = self._recommended_action_for_intent(
            business_intent=business_intent,
            has_approval_draft=bool(approval),
        )

        result: dict[str, Any] = {
            # 旧字段：必须保留
            "sku": context.get("sku") or inventory.get("sku") or sales.get("sku"),
            "warehouse": inventory.get("warehouse"),
            "stock_gap": inventory.get("stock_gap"),
            "forecast_units_next_14d": sales.get("forecast_units_next_14d"),
            "supplier_risk": {
                "supplier_id": supplier.get("supplier_id") or inventory.get("supplier_id"),
                "risk_level": supplier.get("risk_level"),
            },
            "citations": knowledge.get("citations", []),
            "recommended_action": recommended_action,

            # 新字段：兼容扩展，不替代旧字段
            "business_intent": business_intent,
            "intent_explanation": self._intent_explanation(business_intent),
            "requires_approval_draft": business_intent == "create_approval_draft",
        }

        recommendation_text = self._build_recommendation_text(
            intent=business_intent,
            inventory=inventory,
            sales=sales,
            supplier=supplier,
        )
        if recommendation_text:
            result["approval_recommendation_text"] = recommendation_text

        # 只有真实调用 OA 并返回草稿号时，才出现 approval_draft_id
        if approval.get("approval_draft_id"):
            result["approval_draft_id"] = approval["approval_draft_id"]

        return self._sanitize(result)

    def _record_tool_event(
        self,
        run_id: str,
        context: dict[str, Any],
        step: PlanStep,
        status: str,
        args: dict[str, Any],
        output: dict[str, Any] | None = None,
        error: str | None = None,
    ) -> None:
        conn = context.get("conn")
        if conn is None:
            return

        attempts = self.registry.last_call_attempts.get(step.tool_name, 1)
        retry_errors = self.registry.last_call_errors.get(step.tool_name, [])

        payload: dict[str, Any] = {
            "step_id": step.id,
            "status": status,
            "input": self._sanitize(args),
            "attempts": attempts,
        }

        if retry_errors:
            payload["retry_errors"] = retry_errors

        if output is not None:
            payload["output"] = self._summarize_output(step.tool_name, output)

        if error is not None:
            payload["error"] = error

        database.insert_run_event(
            conn,
            run_id,
            "tool.call",
            payload,
            tool_name=step.tool_name,
        )

    def _summarize_output(self, tool_name: str, output: dict[str, Any]) -> dict[str, Any]:
        if tool_name == "erp.get_inventory":
            return self._sanitize(
                {
                    "sku": output.get("sku"),
                    "warehouse": output.get("warehouse"),
                    "stock_gap": output.get("stock_gap"),
                    "supplier_id": output.get("supplier_id"),
                }
            )

        if tool_name == "bi.get_sales":
            return self._sanitize(
                {
                    "sku": output.get("sku"),
                    "forecast_units_next_14d": output.get("forecast_units_next_14d"),
                }
            )

        if tool_name == "knowledge.search":
            return self._sanitize(
                {
                    "citation_count": len(output.get("citations", [])),
                    "filtered_doc_ids": output.get("filtered_doc_ids", []),
                }
            )

        if tool_name == "supplier.get_risk":
            return self._sanitize(
                {
                    "supplier_id": output.get("supplier_id"),
                    "risk_level": output.get("risk_level"),
                }
            )

        if tool_name == "oa.create_approval_draft":
            return self._sanitize(
                {
                    "approval_draft_id": output.get("approval_draft_id"),
                    "status": output.get("status"),
                    "approval_type": output.get("approval_type"),
                }
            )

        return self._sanitize(output)

    # 脱敏函数
    def _sanitize(self, value: Any) -> Any:
        return database.sanitize_for_public(value)

    def _safe_error(self, exc: Exception) -> str:
        message = str(exc).strip() or exc.__class__.__name__
        return message.splitlines()[0][:500]

    # 绕过 app.py 直接把 run 塞进数据库，Executor 也不会调用 OA 写工具。
    def _assert_tool_allowed(
        self,
        run_id: str,
        context: dict[str, Any],
        step: PlanStep,
        args: dict[str, Any],
    ) -> None:
        user_permissions = context.get("user_permissions", [])

        missing_by_tool = self.registry.missing_permissions_by_tool(
            [step.tool_name],
            user_permissions,
        )

        if not missing_by_tool:
            return

        missing = missing_by_tool.get(step.tool_name, [])
        spec = self.registry.get_spec(step.tool_name)

        payload = {
            "step_id": step.id,
            "status": "denied",
            "input": self._sanitize(args),
            "missing_permissions": missing,
            "protected_write": spec.protected_write,
        }

        conn = context.get("conn")
        if conn is not None:
            database.insert_run_event(
                conn,
                run_id,
                "tool.call",
                payload,
                tool_name=step.tool_name,
            )

            database.insert_audit_log(
                conn,
                actor_id=context.get("requested_by", "unknown"),
                action="tool.call",
                resource=step.tool_name,
                decision="deny",
                payload={
                    "run_id": run_id,
                    "step_id": step.id,
                    "missing_permissions": missing,
                    "protected_write": spec.protected_write,
                },
            )

        raise PermissionError(
            f"工具 {step.tool_name} 缺少权限: {', '.join(missing)}"
        )