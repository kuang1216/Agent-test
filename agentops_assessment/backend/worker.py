from __future__ import annotations

import os
from typing import Any

from agentops_assessment.agent.fake_llm import FakeLLM
from agentops_assessment.agent.executor import Executor
from agentops_assessment.agent.planner import Planner
from agentops_assessment.agent.tools import ToolRegistry
from agentops_assessment.backend import database
from agentops_assessment.backend.seed import fixtures_dir

def _safe_error(exc: Exception) -> str:
    """将异常转换为稳定、可解释、不会暴露堆栈的错误信息。"""
    if isinstance(exc, PermissionError):
        return f"permission_denied: {database.safe_error_message(exc)}"

    return database.safe_error_message(exc)


def _estimate_token_cost(prompt: str, plan_size: int) -> int:
    """使用 FakeLLM 做确定性 token 成本估算。"""
    llm_result = FakeLLM().complete(prompt)
    return int(
        llm_result.get("prompt_tokens", 0)
        + llm_result.get("completion_tokens", 0)
        + plan_size
    )


def execute_run(run_id: str) -> None:
    """后台执行入口。

    - 只认领 queued 状态的 run，避免同一个 run 被重复执行；
    - 读取 run/task/user 上下文；
    - Planner 识别 SKU 和业务意图；
    - Executor 调用 ERP、BI、知识库、供应商风险和 OA 工具；
    - 成功时保存 result_json、token_cost、completed；
    - 失败时保存 error、failed，并保留可解释事件。
    """
    try:
        with database.connect() as conn:
            database.init_db(conn)

            now = database.now_iso()

            # 只有 queued 状态的 run 才能被 worker 认领。
            # 如果同一个 run 被重复执行，第二次会直接 return，
            # 避免重复调用工具和重复创建 OA 草稿。
            claim = conn.execute(
                """
                UPDATE runs
                SET status = ?,
                    started_at = COALESCE(started_at, ?),
                    error = ?
                WHERE id = ?
                  AND status = ?
                """,
                ("running", now, None, run_id, "queued"),
            )

            if claim.rowcount == 0:
                conn.commit()
                return

            row = conn.execute(
                """
                SELECT
                    runs.id AS run_id,
                    runs.task_id AS task_id,
                    runs.requested_by AS requested_by,
                    tasks.title AS title,
                    tasks.prompt AS prompt,
                    tasks.created_by AS created_by,
                    users.permissions_json AS permissions_json
                FROM runs
                JOIN tasks ON tasks.id = runs.task_id
                JOIN users ON users.id = runs.requested_by
                WHERE runs.id = ?
                """,
                (run_id,),
            ).fetchone()

            if row is None:
                conn.commit()
                return

            task_id = row["task_id"]

            conn.execute(
                """
                UPDATE tasks
                SET status = ?, updated_at = ?
                WHERE id = ?
                """,
                ("running", now, task_id),
            )

            database.insert_run_event(
                conn,
                run_id,
                "run.started",
                {
                    "status": "running",
                    "task_id": task_id,
                },
            )

            conn.commit()

            user_permissions = database.decode_json(row["permissions_json"], [])

            context: dict[str, Any] = {
                "conn": conn,
                "run_id": run_id,
                "task_id": task_id,
                "requested_by": row["requested_by"],
                "created_by": row["created_by"],
                "title": row["title"],
                "prompt": row["prompt"],
                "user_permissions": user_permissions,
            }

            planner = Planner()
            plan = planner.create_plan(row["prompt"], context=context)

            # 用环境变量控制供应商接口是否第一次失败。
            # 测试瞬时失败重试成功时，可以设置：
            # $env:ASSESSMENT_SUPPLIER_FAIL_FIRST = "1"
            supplier_fail_first = os.getenv(
                "ASSESSMENT_SUPPLIER_FAIL_FIRST",
                "",
            ).lower() in {"1", "true", "yes"}

            registry = ToolRegistry.with_default_clients(
                fixtures_dir=fixtures_dir(),
                retry_attempts=2,
                supplier_fail_first=supplier_fail_first,
            )

            executor = Executor(registry=registry)
            state = executor.execute(
                run_id=run_id,
                plan=plan,
                context=context,
            )

            token_cost = _estimate_token_cost(row["prompt"], len(plan))
            finished_at = database.now_iso()

            conn.execute(
                """
                UPDATE runs
                SET status = ?,
                    result_json = ?,
                    error = ?,
                    token_cost = ?,
                    finished_at = ?
                WHERE id = ?
                """,
                (
                    "completed",
                    database.encode_json(database.sanitize_for_public(state.result or {})),
                    None,
                    token_cost,
                    finished_at,
                    run_id,
                ),
            )

            conn.execute(
                """
                UPDATE tasks
                SET status = ?, updated_at = ?
                WHERE id = ?
                """,
                ("completed", finished_at, task_id),
            )

            conn.commit()

    except Exception as exc:
        error = _safe_error(exc)

        with database.connect() as conn:
            database.init_db(conn)

            row = conn.execute(
                "SELECT task_id FROM runs WHERE id = ?",
                (run_id,),
            ).fetchone()

            if row is None:
                return

            task_id = row["task_id"]
            finished_at = database.now_iso()

            database.insert_run_event(
                conn,
                run_id,
                "run.failed",
                {
                    "status": "failed",
                    "error": error,
                },
            )

            conn.execute(
                """
                UPDATE runs
                SET status = ?,
                    error = ?,
                    token_cost = COALESCE(token_cost, 0),
                    finished_at = ?
                WHERE id = ?
                """,
                ("failed", error, finished_at, run_id),
            )

            conn.execute(
                """
                UPDATE tasks
                SET status = ?, updated_at = ?
                WHERE id = ?
                """,
                ("failed", finished_at, task_id),
            )

            conn.commit()