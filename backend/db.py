from __future__ import annotations

import json
import sqlite3
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

DEFAULT_DB_PATH = Path(__file__).resolve().parent.parent / "data" / "codecraft_runs.db"

# Default per-1M-token USD rates (configurable via env or function args)
DEFAULT_PROMPT_RATE_PER_1M = 0.30
DEFAULT_OUTPUT_RATE_PER_1M = 2.50


def get_connection(db_path: Path | str = DEFAULT_DB_PATH) -> sqlite3.Connection:
    path = Path(db_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path), check_same_thread=False)
    conn.row_factory = sqlite3.Row
    return conn


def init_db(db_path: Path | str = DEFAULT_DB_PATH) -> None:
    conn = get_connection(db_path)
    try:
        with conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS pipeline_runs (
                    run_id TEXT PRIMARY KEY,
                    created_at TEXT NOT NULL,
                    mode TEXT NOT NULL,
                    status TEXT NOT NULL,
                    review_status TEXT NOT NULL DEFAULT 'pending',
                    review_note TEXT,
                    reviewed_at TEXT,
                    baseline_parity REAL NOT NULL DEFAULT 0.0,
                    final_parity REAL NOT NULL DEFAULT 0.0,
                    retries_used INTEGER NOT NULL DEFAULT 0,
                    prompt_tokens INTEGER NOT NULL DEFAULT 0,
                    output_tokens INTEGER NOT NULL DEFAULT 0,
                    total_tokens INTEGER NOT NULL DEFAULT 0,
                    latency_ms REAL NOT NULL DEFAULT 0.0,
                    estimated_cost_usd REAL NOT NULL DEFAULT 0.0,
                    java_code TEXT,
                    payload_json TEXT NOT NULL
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS run_retries (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    run_id TEXT NOT NULL,
                    attempt_number INTEGER NOT NULL,
                    compiled INTEGER NOT NULL,
                    parity_rate REAL NOT NULL,
                    mismatch_count INTEGER NOT NULL,
                    prompt_tokens INTEGER NOT NULL DEFAULT 0,
                    output_tokens INTEGER NOT NULL DEFAULT 0,
                    latency_ms REAL NOT NULL DEFAULT 0.0,
                    error_summary TEXT,
                    created_at TEXT NOT NULL,
                    FOREIGN KEY (run_id) REFERENCES pipeline_runs (run_id)
                )
                """
            )
    finally:
        conn.close()


def estimate_cost_usd(
    prompt_tokens: int,
    output_tokens: int,
    prompt_rate_per_1m: float = DEFAULT_PROMPT_RATE_PER_1M,
    output_rate_per_1m: float = DEFAULT_OUTPUT_RATE_PER_1M,
) -> float:
    prompt_cost = (max(0, prompt_tokens) / 1_000_000.0) * prompt_rate_per_1m
    output_cost = (max(0, output_tokens) / 1_000_000.0) * output_rate_per_1m
    return round(prompt_cost + output_cost, 8)


def log_pipeline_run(
    result: dict[str, Any],
    mode: str = "verified",
    retries_used: int = 0,
    retry_events: list[dict[str, Any]] | None = None,
    db_path: Path | str = DEFAULT_DB_PATH,
) -> str:
    init_db(db_path)
    run_id = str(result.get("run_id") or uuid.uuid4())
    now_iso = datetime.now(timezone.utc).isoformat()

    telemetry = result.get("telemetry") or {}
    prompt_tokens = int(telemetry.get("total_prompt_tokens", telemetry.get("prompt_tokens", 0)) or 0)
    output_tokens = int(telemetry.get("total_output_tokens", telemetry.get("output_tokens", 0)) or 0)
    total_tokens = int(telemetry.get("total_tokens", prompt_tokens + output_tokens) or (prompt_tokens + output_tokens))
    latency_ms = float(telemetry.get("total_latency_ms", telemetry.get("latency_ms", 0.0)) or 0.0)
    cost_usd = float(
        telemetry.get("estimated_cost_usd")
        if telemetry.get("estimated_cost_usd") is not None
        else estimate_cost_usd(prompt_tokens, output_tokens)
    )

    enriched_result = {
        **result,
        "run_id": run_id,
        "review_status": result.get("review_status", "pending"),
        "telemetry": {
            **telemetry,
            "total_prompt_tokens": prompt_tokens,
            "total_output_tokens": output_tokens,
            "total_tokens": total_tokens,
            "total_latency_ms": latency_ms,
            "estimated_cost_usd": cost_usd,
        },
    }

    conn = get_connection(db_path)
    try:
        with conn:
            conn.execute(
                """
                INSERT INTO pipeline_runs (
                    run_id, created_at, mode, status, review_status,
                    baseline_parity, final_parity, retries_used,
                    prompt_tokens, output_tokens, total_tokens,
                    latency_ms, estimated_cost_usd, java_code, payload_json
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    run_id,
                    now_iso,
                    mode,
                    str(result.get("status", "unverified_needs_review")),
                    str(enriched_result["review_status"]),
                    float(result.get("baseline_parity", 0.0) or 0.0),
                    float(result.get("final_parity", 0.0) or 0.0),
                    int(retries_used),
                    prompt_tokens,
                    output_tokens,
                    total_tokens,
                    latency_ms,
                    cost_usd,
                    result.get("java_code", ""),
                    json.dumps(enriched_result, default=str),
                ),
            )

            for idx, ev in enumerate(retry_events or [], start=1):
                conn.execute(
                    """
                    INSERT INTO run_retries (
                        run_id, attempt_number, compiled, parity_rate,
                        mismatch_count, prompt_tokens, output_tokens,
                        latency_ms, error_summary, created_at
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        run_id,
                        int(ev.get("attempt_number", idx)),
                        1 if ev.get("compiled") else 0,
                        float(ev.get("parity_rate", 0.0) or 0.0),
                        int(ev.get("mismatch_count", len(ev.get("mismatches") or []))),
                        int(ev.get("prompt_tokens", 0) or 0),
                        int(ev.get("output_tokens", 0) or 0),
                        float(ev.get("latency_ms", 0.0) or 0.0),
                        str(ev.get("error_summary", "")),
                        now_iso,
                    ),
                )
    finally:
        conn.close()

    return run_id


def get_run(run_id: str, db_path: Path | str = DEFAULT_DB_PATH) -> dict[str, Any] | None:
    init_db(db_path)
    conn = get_connection(db_path)
    try:
        row = conn.execute("SELECT * FROM pipeline_runs WHERE run_id = ?", (run_id,)).fetchone()
        if not row:
            return None
        payload = json.loads(row["payload_json"])
        payload["run_id"] = row["run_id"]
        payload["created_at"] = row["created_at"]
        payload["mode"] = row["mode"]
        payload["review_status"] = row["review_status"]
        payload["review_note"] = row["review_note"]
        payload["reviewed_at"] = row["reviewed_at"]
        payload["retries_used"] = row["retries_used"]
        payload["telemetry"]["estimated_cost_usd"] = row["estimated_cost_usd"]
        return payload
    finally:
        conn.close()


def list_runs(limit: int = 50, db_path: Path | str = DEFAULT_DB_PATH) -> list[dict[str, Any]]:
    init_db(db_path)
    conn = get_connection(db_path)
    try:
        rows = conn.execute(
            """
            SELECT run_id, created_at, mode, status, review_status,
                   baseline_parity, final_parity, retries_used,
                   prompt_tokens, output_tokens, total_tokens,
                   latency_ms, estimated_cost_usd
            FROM pipeline_runs
            ORDER BY created_at DESC
            LIMIT ?
            """,
            (limit,),
        ).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


def record_review_decision(
    run_id: str,
    action: str,
    edited_java_code: str | None = None,
    reviewer_note: str | None = None,
    db_path: Path | str = DEFAULT_DB_PATH,
) -> dict[str, Any] | None:
    init_db(db_path)
    normalized_action = action.strip().lower()
    if normalized_action not in {"approve", "edit", "reject"}:
        raise ValueError("action must be one of: approve, edit, reject")

    status_map = {
        "approve": "approved",
        "edit": "edited_approved",
        "reject": "rejected",
    }
    pipeline_status_map = {
        "approve": "verified",
        "edit": "verified",
        "reject": "unverified_needs_review",
    }

    now_iso = datetime.now(timezone.utc).isoformat()
    conn = get_connection(db_path)
    try:
        row = conn.execute("SELECT * FROM pipeline_runs WHERE run_id = ?", (run_id,)).fetchone()
        if not row:
            return None

        payload = json.loads(row["payload_json"])
        updated_java = edited_java_code if (normalized_action == "edit" and edited_java_code is not None) else row["java_code"]

        payload["java_code"] = updated_java
        payload["review_status"] = status_map[normalized_action]
        payload["review_note"] = reviewer_note
        payload["reviewed_at"] = now_iso
        payload["status"] = pipeline_status_map[normalized_action]

        with conn:
            conn.execute(
                """
                UPDATE pipeline_runs
                SET review_status = ?,
                    review_note = ?,
                    reviewed_at = ?,
                    status = ?,
                    java_code = ?,
                    payload_json = ?
                WHERE run_id = ?
                """,
                (
                    status_map[normalized_action],
                    reviewer_note,
                    now_iso,
                    pipeline_status_map[normalized_action],
                    updated_java,
                    json.dumps(payload, default=str),
                    run_id,
                ),
            )
    finally:
        conn.close()

    return get_run(run_id, db_path=db_path)