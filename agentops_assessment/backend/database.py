from __future__ import annotations

import json
import os
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ROOT_DIR = Path(__file__).resolve().parents[2]
DEFAULT_DB_PATH = ROOT_DIR / ".data" / "assessment.sqlite"


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def get_db_path() -> Path:
    return Path(os.getenv("ASSESSMENT_DB_PATH", str(DEFAULT_DB_PATH)))


def connect(db_path: str | Path | None = None) -> sqlite3.Connection:
    path = Path(db_path) if db_path else get_db_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def init_db(conn: sqlite3.Connection) -> None:
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS users (
            id TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            roles_json TEXT NOT NULL,
            permissions_json TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS tasks (
            id TEXT PRIMARY KEY,
            created_by TEXT NOT NULL,
            title TEXT NOT NULL,
            prompt TEXT NOT NULL,
            status TEXT NOT NULL,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            FOREIGN KEY(created_by) REFERENCES users(id)
        );

        CREATE TABLE IF NOT EXISTS runs (
            id TEXT PRIMARY KEY,
            task_id TEXT NOT NULL,
            requested_by TEXT NOT NULL,
            status TEXT NOT NULL,
            result_json TEXT,
            error TEXT,
            token_cost INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL,
            started_at TEXT,
            finished_at TEXT,
            FOREIGN KEY(task_id) REFERENCES tasks(id),
            FOREIGN KEY(requested_by) REFERENCES users(id)
        );

        CREATE TABLE IF NOT EXISTS run_events (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            run_id TEXT NOT NULL,
            seq INTEGER NOT NULL,
            type TEXT NOT NULL,
            tool_name TEXT,
            payload_json TEXT NOT NULL,
            created_at TEXT NOT NULL,
            FOREIGN KEY(run_id) REFERENCES runs(id)
        );

        CREATE TABLE IF NOT EXISTS audit_logs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            actor_id TEXT NOT NULL,
            action TEXT NOT NULL,
            resource TEXT NOT NULL,
            decision TEXT NOT NULL,
            payload_json TEXT NOT NULL,
            created_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS knowledge_chunks (
            id TEXT PRIMARY KEY,
            doc_id TEXT NOT NULL,
            source_path TEXT NOT NULL,
            title TEXT NOT NULL,
            permission TEXT NOT NULL,
            content TEXT NOT NULL,
            embedding_json TEXT
        );
        """
    )
    conn.commit()


def reset_tables(conn: sqlite3.Connection) -> None:
    conn.executescript(
        """
        DELETE FROM run_events;
        DELETE FROM audit_logs;
        DELETE FROM runs;
        DELETE FROM tasks;
        DELETE FROM knowledge_chunks;
        DELETE FROM users;
        """
    )
    conn.commit()


def encode_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True)


def decode_json(value: str | None, default: Any = None) -> Any:
    if value is None:
        return default
    return json.loads(value)


SENSITIVE_EXACT_KEYS = {
    "vendor_secret",
    "unit_cost_usd",
    "debug",
    "candidate_note",
    "credential",
    "credentials",
    "password",
    "secret",
    "api_key",
    "access_key",
    "private_key",
    "stack_trace",
    "traceback",
    "raw_exception",
    "internal_contract_terms",
    "contract_secret",
    "supplier_rebate",
    "internal_rebate",
}

SENSITIVE_KEY_PARTS = (
    "credential",
    "password",
    "secret",
    "api_key",
    "private_key",
    "stack_trace",
    "traceback",
    "raw_exception",
    "internal_contract",
    "contract_secret",
    "supplier_rebate",
    "internal_rebate",
)

SENSITIVE_TEXT_MARKERS = (
    "vendor_secret",
    "unit_cost_usd",
    "credential",
    "credentials",
    "password",
    "api_key",
    "private_key",
    "access_key",
    "secret",
    "stack trace",
    "traceback",
    "internal contract",
    "contract secret",
    "supplier rebate",
    "internal rebate",
    "供应商内部返利",
    "合同机密",
    "内部合同条款",
    "凭证",
    "原始异常堆栈",
)


def _is_sensitive_key(key: str) -> bool:
    normalized = key.strip().lower()

    # token_cost 是公开成本字段，不应被误删。
    if normalized == "token_cost":
        return False

    if normalized in SENSITIVE_EXACT_KEYS:
        return True

    return any(part in normalized for part in SENSITIVE_KEY_PARTS)


def _looks_sensitive_text(value: str) -> bool:
    lowered = value.lower()
    return any(marker in lowered for marker in SENSITIVE_TEXT_MARKERS)


def sanitize_for_public(value: Any) -> Any:
    """递归脱敏可对外展示的数据。

    规则：
    - 敏感 key 直接删除，避免字段名本身泄露；
    - 字符串中出现敏感标记时替换为 [REDACTED]；
    - 保留 token_cost，因为它是公开契约字段；
    - 不修改普通业务字段，如 sku、warehouse、stock_gap、citations。
    """
    if isinstance(value, dict):
        clean: dict[str, Any] = {}

        for key, item in value.items():
            key_text = str(key)

            if _is_sensitive_key(key_text):
                continue

            clean[key_text] = sanitize_for_public(item)

        return clean

    if isinstance(value, list):
        return [sanitize_for_public(item) for item in value]

    if isinstance(value, tuple):
        return [sanitize_for_public(item) for item in value]

    if isinstance(value, str):
        if _looks_sensitive_text(value):
            return "[REDACTED]"
        return value

    return value


def safe_error_message(exc: Exception) -> str:
    """生成稳定、可解释且脱敏的错误摘要。"""
    message = str(exc).strip() or exc.__class__.__name__
    message = message.splitlines()[0][:500]
    sanitized = sanitize_for_public(message)

    if not isinstance(sanitized, str):
        return exc.__class__.__name__

    return sanitized


def row_to_dict(row: sqlite3.Row | None) -> dict[str, Any] | None:
    if row is None:
        return None
    return dict(row)


def next_event_seq(conn: sqlite3.Connection, run_id: str) -> int:
    row = conn.execute(
        "SELECT COALESCE(MAX(seq), 0) + 1 AS next_seq FROM run_events WHERE run_id = ?",
        (run_id,),
    ).fetchone()
    return int(row["next_seq"])


def insert_run_event(
    conn: sqlite3.Connection,
    run_id: str,
    event_type: str,
    payload: dict[str, Any],
    tool_name: str | None = None,
) -> None:
    conn.execute(
        """
        INSERT INTO run_events (run_id, seq, type, tool_name, payload_json, created_at)
        VALUES (?, ?, ?, ?, ?, ?)
        """,
        (
            run_id,
            next_event_seq(conn, run_id),
            event_type,
            tool_name,
            encode_json(sanitize_for_public(payload)),
            now_iso(),
        ),
    )
    conn.commit()


def insert_audit_log(
    conn: sqlite3.Connection,
    actor_id: str,
    action: str,
    resource: str,
    payload: dict[str, Any],
    decision: str = "allow",
) -> None:
    conn.execute(
        """
        INSERT INTO audit_logs (actor_id, action, resource, decision, payload_json, created_at)
        VALUES (?, ?, ?, ?, ?, ?)
        """,
        (actor_id, action, resource, decision, encode_json(sanitize_for_public(payload)), now_iso()),
    )
    conn.commit()

