from __future__ import annotations

import sqlite3
from collections import Counter, defaultdict
from datetime import datetime, timezone
from typing import Any

from agentops_assessment.backend import database


STALE_RUNNING_SECONDS = 300


def _parse_dt(value: str | None) -> datetime | None:
    if not value:
        return None

    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None

    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)

    return dt


def _duration_seconds(started_at: str | None, finished_at: str | None) -> float | None:
    start = _parse_dt(started_at)
    finish = _parse_dt(finished_at)

    if start is None or finish is None:
        return None

    seconds = (finish - start).total_seconds()
    return max(0.0, seconds)


def _seconds_since(value: str | None, now: datetime) -> float | None:
    dt = _parse_dt(value)
    if dt is None:
        return None

    seconds = (now - dt).total_seconds()
    return max(0.0, seconds)


def _decode_payload(payload_json: str | None) -> dict[str, Any]:
    try:
        payload = database.decode_json(payload_json, {})
    except Exception:
        return {}

    if isinstance(payload, dict):
        return database.sanitize_for_public(payload)

    return {}


def _status_counts(conn: sqlite3.Connection) -> dict[str, int]:
    rows = conn.execute(
        """
        SELECT status, COUNT(*) AS c
        FROM runs
        GROUP BY status
        """
    ).fetchall()

    return {row["status"]: row["c"] for row in rows}


def _token_cost_by_status(conn: sqlite3.Connection) -> dict[str, int]:
    rows = conn.execute(
        """
        SELECT status, COALESCE(SUM(token_cost), 0) AS c
        FROM runs
        GROUP BY status
        """
    ).fetchall()

    return {row["status"]: row["c"] for row in rows}


def _average_run_seconds(conn: sqlite3.Connection) -> float:
    rows = conn.execute(
        """
        SELECT started_at, finished_at
        FROM runs
        WHERE started_at IS NOT NULL
          AND finished_at IS NOT NULL
        """
    ).fetchall()

    durations: list[float] = []

    for row in rows:
        duration = _duration_seconds(row["started_at"], row["finished_at"])
        if duration is not None:
            durations.append(duration)

    if not durations:
        return 0

    return round(sum(durations) / len(durations), 3)


def _recent_failures(conn: sqlite3.Connection, limit: int = 10) -> list[dict[str, Any]]:
    rows = conn.execute(
        """
        SELECT
            runs.id AS run_id,
            runs.task_id AS task_id,
            runs.requested_by AS requested_by,
            runs.error AS error,
            runs.created_at AS created_at,
            runs.started_at AS started_at,
            runs.finished_at AS finished_at,
            runs.token_cost AS token_cost,
            tasks.title AS task_title
        FROM runs
        JOIN tasks ON tasks.id = runs.task_id
        WHERE runs.status = 'failed'
        ORDER BY runs.finished_at DESC, runs.created_at DESC
        LIMIT ?
        """,
        (limit,),
    ).fetchall()

    failures: list[dict[str, Any]] = []

    for row in rows:
        failures.append(
            database.sanitize_for_public(
                {
                    "run_id": row["run_id"],
                    "task_id": row["task_id"],
                    "task_title": row["task_title"],
                    "requested_by": row["requested_by"],
                    "error": row["error"],
                    "duration_seconds": _duration_seconds(
                        row["started_at"],
                        row["finished_at"],
                    ),
                    "token_cost": row["token_cost"],
                    "created_at": row["created_at"],
                    "finished_at": row["finished_at"],
                }
            )
        )

    return failures


def _tool_metrics(conn: sqlite3.Connection) -> tuple[dict[str, int], dict[str, dict[str, int]], dict[str, int]]:
    rows = conn.execute(
        """
        SELECT tool_name, payload_json
        FROM run_events
        WHERE tool_name IS NOT NULL
        """
    ).fetchall()

    tool_counts: Counter[str] = Counter()
    status_counts: dict[str, Counter[str]] = defaultdict(Counter)
    retry_counts: Counter[str] = Counter()

    for row in rows:
        tool_name = row["tool_name"]
        tool_counts[tool_name] += 1

        payload = _decode_payload(row["payload_json"])
        status = payload.get("status", "unknown")
        status_counts[tool_name][str(status)] += 1

        attempts = payload.get("attempts")
        if isinstance(attempts, int) and attempts > 1:
            retry_counts[tool_name] += attempts - 1

    return (
        dict(tool_counts),
        {tool: dict(counter) for tool, counter in status_counts.items()},
        dict(retry_counts),
    )


def _queue_health(conn: sqlite3.Connection) -> dict[str, Any]:
    now = datetime.now(timezone.utc)

    queued_count = conn.execute(
        "SELECT COUNT(*) AS c FROM runs WHERE status = 'queued'"
    ).fetchone()["c"]

    running_count = conn.execute(
        "SELECT COUNT(*) AS c FROM runs WHERE status = 'running'"
    ).fetchone()["c"]

    oldest_queued = conn.execute(
        """
        SELECT created_at
        FROM runs
        WHERE status = 'queued'
        ORDER BY created_at ASC
        LIMIT 1
        """
    ).fetchone()

    oldest_queued_seconds = 0
    if oldest_queued:
        seconds = _seconds_since(oldest_queued["created_at"], now)
        oldest_queued_seconds = round(seconds or 0, 3)

    running_rows = conn.execute(
        """
        SELECT id, started_at
        FROM runs
        WHERE status = 'running'
        ORDER BY started_at ASC
        """
    ).fetchall()

    stale_running_run_ids: list[str] = []

    for row in running_rows:
        age = _seconds_since(row["started_at"], now)
        if age is not None and age >= STALE_RUNNING_SECONDS:
            stale_running_run_ids.append(row["id"])

    return {
        "queued_count": queued_count,
        "running_count": running_count,
        "oldest_queued_seconds": oldest_queued_seconds,
        "stale_running_count": len(stale_running_run_ids),
        "stale_running_threshold_seconds": STALE_RUNNING_SECONDS,
        "stale_running_run_ids": stale_running_run_ids[:10],
    }


def _permission_denials(conn: sqlite3.Connection, limit: int = 10) -> tuple[int, dict[str, int], list[dict[str, Any]]]:
    denial_count = conn.execute(
        """
        SELECT COUNT(*) AS c
        FROM audit_logs
        WHERE decision = 'deny'
        """
    ).fetchone()["c"]

    by_action_rows = conn.execute(
        """
        SELECT action, COUNT(*) AS c
        FROM audit_logs
        WHERE decision = 'deny'
        GROUP BY action
        """
    ).fetchall()

    by_action = {
        row["action"]: row["c"]
        for row in by_action_rows
    }

    rows = conn.execute(
        """
        SELECT actor_id, action, resource, decision, payload_json, created_at
        FROM audit_logs
        WHERE decision = 'deny'
        ORDER BY id DESC
        LIMIT ?
        """,
        (limit,),
    ).fetchall()

    recent: list[dict[str, Any]] = []

    for row in rows:
        recent.append(
            database.sanitize_for_public(
                {
                    "actor_id": row["actor_id"],
                    "action": row["action"],
                    "resource": row["resource"],
                    "decision": row["decision"],
                    "payload": _decode_payload(row["payload_json"]),
                    "created_at": row["created_at"],
                }
            )
        )

    return denial_count, by_action, recent


def build_dashboard(conn: sqlite3.Connection) -> dict:
    task_count = conn.execute("SELECT COUNT(*) AS c FROM tasks").fetchone()["c"]
    run_count = conn.execute("SELECT COUNT(*) AS c FROM runs").fetchone()["c"]

    status_counts = _status_counts(conn)

    failed_count = status_counts.get("failed", 0)
    completed_count = status_counts.get("completed", 0)

    token_cost = conn.execute(
        "SELECT COALESCE(SUM(token_cost), 0) AS c FROM runs"
    ).fetchone()["c"]

    tool_call_counts, tool_call_status_counts, tool_retry_counts = _tool_metrics(conn)

    permission_denial_count, permission_denials_by_action, recent_permission_denials = (
        _permission_denials(conn)
    )

    return database.sanitize_for_public(
        {
            # README 公开契约字段：不要删除或改名
            "task_count": task_count,
            "run_count": run_count,
            "completed_count": completed_count,
            "failed_count": failed_count,
            "failure_rate": failed_count / run_count if run_count else 0,
            "token_cost": token_cost,
            "average_run_seconds": _average_run_seconds(conn),
            "tool_call_counts": tool_call_counts,
            "recent_failures": _recent_failures(conn),
            "generated_at": database.now_iso(),

            # 兼容扩展字段：用于 P2 可观测性
            "run_status_counts": status_counts,
            "token_cost_by_status": _token_cost_by_status(conn),
            "tool_call_status_counts": tool_call_status_counts,
            "tool_retry_counts": tool_retry_counts,
            "queue_health": _queue_health(conn),
            "permission_denial_count": permission_denial_count,
            "permission_denials_by_action": permission_denials_by_action,
            "recent_permission_denials": recent_permission_denials,
        }
    )