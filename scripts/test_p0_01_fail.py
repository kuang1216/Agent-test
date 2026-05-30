from __future__ import annotations

import json
import uuid

from agentops_assessment.backend import database
from agentops_assessment.backend import worker


def main() -> None:
    task_id = str(uuid.uuid4())
    run_id = str(uuid.uuid4())
    now = database.now_iso()

    with database.connect() as conn:
        database.init_db(conn)

        user = conn.execute("SELECT id FROM users WHERE id = ?", ("alice",)).fetchone()
        if user is None:
            raise RuntimeError(
                "Missing user alice. Please run: py -m agentops_assessment.backend.seed"
            )

        conn.execute(
            """
            INSERT INTO tasks (id, created_by, title, prompt, status, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                task_id,
                "alice",
                "P0 failed path test",
                "Analyze SKU-001 inventory anomaly for failed path test.",
                "created",
                now,
                now,
            ),
        )

        conn.execute(
            """
            INSERT INTO runs (id, task_id, requested_by, status, created_at)
            VALUES (?, ?, ?, ?, ?)
            """,
            (
                run_id,
                task_id,
                "alice",
                "queued",
                now,
            ),
        )

        conn.commit()

    # 制造一个“执行中失败”。
    # 这里选择让 _build_minimal_result 抛错：
    # 好处是 FakeLLM 已经执行过，token_cost 应该已经被计算出来。
    if not hasattr(worker, "_build_minimal_result"):
        raise RuntimeError(
            "worker._build_minimal_result not found. "
            "Please use the worker.py version that defines this helper."
        )

    original_builder = worker._build_minimal_result

    def failing_builder(*args, **kwargs):
        raise RuntimeError("simulated failure after token usage")

    worker._build_minimal_result = failing_builder

    try:
        worker.execute_run(run_id)
    finally:
        worker._build_minimal_result = original_builder

    with database.connect() as conn:
        database.init_db(conn)

        run = conn.execute(
            """
            SELECT id, task_id, requested_by, status, result_json, error,
                   token_cost, created_at, started_at, finished_at
            FROM runs
            WHERE id = ?
            """,
            (run_id,),
        ).fetchone()

        events = conn.execute(
            """
            SELECT seq, type, tool_name, payload_json, created_at
            FROM run_events
            WHERE run_id = ?
            ORDER BY seq ASC
            """,
            (run_id,),
        ).fetchall()

    if run is None:
        raise AssertionError("Run was not created.")

    event_list = [
        {
            "seq": row["seq"],
            "type": row["type"],
            "tool_name": row["tool_name"],
            "payload": database.decode_json(row["payload_json"], {}),
            "created_at": row["created_at"],
        }
        for row in events
    ]

    output = {
        "run": {
            "id": run["id"],
            "task_id": run["task_id"],
            "requested_by": run["requested_by"],
            "status": run["status"],
            "result": database.decode_json(run["result_json"], None),
            "error": run["error"],
            "token_cost": run["token_cost"],
            "created_at": run["created_at"],
            "started_at": run["started_at"],
            "finished_at": run["finished_at"],
        },
        "events": event_list,
    }

    print(json.dumps(output, ensure_ascii=False, indent=2))

    assert run["status"] == "failed", f"Expected failed, got {run['status']}"
    assert run["result_json"] is None, "Failed run should not have result_json."
    assert run["error"], "Failed run should have error."
    assert "simulated failure after token usage" in run["error"], run["error"]
    assert run["started_at"], "Failed run should have started_at."
    assert run["finished_at"], "Failed run should have finished_at."
    assert run["token_cost"] >= 0, "Failed run should persist token_cost."

    event_types = [event["type"] for event in event_list]
    assert "run.started" in event_types, "Missing run.started event."
    assert "run.failed" in event_types, "Missing run.failed event."
    assert "run.completed" not in event_types, "Failed run must not have run.completed event."

    print("\nP0 failed path test passed.")


if __name__ == "__main__":
    main()