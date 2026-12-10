from __future__ import annotations

from typing import Any, Callable, Literal

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field

from backend.db import get_run, init_db, list_runs, log_pipeline_run, record_review_decision
from backend.repair_loop import run_verified_pipeline

# Attempt to import Thanu Sri's runner; fall back cleanly if not yet present.
try:
    from backend.runners import run_java_against_ground_truth as _thanu_runner  # type: ignore
except ImportError:
    try:
        from backend.runners import execute_and_diff as _thanu_runner  # type: ignore
    except ImportError:
        _thanu_runner = None


def _default_line_diff_runner(cobol_ground_truth_output: str) -> Callable[[str], dict[str, Any]]:
    expected_lines = [line.rstrip("\r\n") for line in cobol_ground_truth_output.splitlines() if line.strip()]

    def _runner(java_code: str) -> dict[str, Any]:
        has_class = "class ModernizedBatch" in java_code
        if not has_class:
            return {
                "compiled": False,
                "parity_rate": 0.0,
                "mismatches": [
                    {
                        "record": idx + 1,
                        "expected": exp,
                        "actual": "<MISSING ModernizedBatch CLASS>",
                    }
                    for idx, exp in enumerate(expected_lines)
                ],
                "raw_output_or_error": "Fallback runner: ModernizedBatch class not found; backend/runners.py not yet active.",
            }

        return {
            "compiled": True,
            "parity_rate": 0.0 if expected_lines else 100.0,
            "mismatches": [
                {
                    "record": idx + 1,
                    "expected": exp,
                    "actual": "<PENDING Thanu Sri backend/runners.py execution>",
                }
                for idx, exp in enumerate(expected_lines)
            ],
            "raw_output_or_error": "Fallback runner executed (backend/runners.py not yet connected).",
        }

    return _runner


def resolve_runner(
    cobol_ground_truth_output: str,
    test_dat_content: str | None = None,
) -> Callable[[str], dict[str, Any]]:
    if _thanu_runner is not None:
        def _wrapped_thanu(java_code: str) -> dict[str, Any]:
            try:
                if test_dat_content is not None:
                    return _thanu_runner(
                        java_code=java_code,
                        cobol_ground_truth_output=cobol_ground_truth_output,
                        test_dat_content=test_dat_content,
                    )
                return _thanu_runner(java_code, cobol_ground_truth_output)
            except TypeError:
                return _thanu_runner(java_code)

        return _wrapped_thanu

    return _default_line_diff_runner(cobol_ground_truth_output)


def _format_numbered_cobol(cobol_code: str) -> str:
    lines = cobol_code.splitlines()
    return "\n".join(f"{idx:4d} | {line}" for idx, line in enumerate(lines, start=1))


def normalize_ui_payload(
    raw_result: dict[str, Any],
    cobol_code: str,
    runner_result: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Ensures every field required by Greeshma's UI is present and JSON-serializable."""
    runner_result = runner_result or {}
    final_parity = float(raw_result.get("final_parity", runner_result.get("parity_rate", 0.0)) or 0.0)
    baseline_parity = float(raw_result.get("baseline_parity", final_parity) or 0.0)

    status = raw_result.get("status")
    if status not in {"verified", "unverified_needs_review"}:
        compiled = bool(runner_result.get("compiled", True))
        status = "verified" if (compiled and final_parity >= 100.0) else "unverified_needs_review"

    mismatches = raw_result.get("diff_mismatches")
    if mismatches is None:
        mismatches = runner_result.get("mismatches", [])

    telemetry = raw_result.get("telemetry") or {}
    prompt_tokens = int(telemetry.get("total_prompt_tokens", telemetry.get("prompt_tokens", 0)) or 0)
    output_tokens = int(telemetry.get("total_output_tokens", telemetry.get("output_tokens", 0)) or 0)
    latency_ms = float(telemetry.get("total_latency_ms", telemetry.get("latency_ms", 0.0)) or 0.0)

    return {
        "run_id": raw_result.get("run_id"),
        "status": status,
        "review_status": raw_result.get("review_status", "pending"),
        "baseline_parity": baseline_parity,
        "final_parity": final_parity,
        "numbered_cobol": raw_result.get("numbered_cobol") or _format_numbered_cobol(cobol_code),
        "java_code": raw_result.get("java_code", ""),
        "business_rules": raw_result.get("business_rules", []),
        "traceability": raw_result.get("traceability", []),
        "diff_mismatches": mismatches,
        "telemetry": {
            "total_prompt_tokens": prompt_tokens,
            "total_output_tokens": output_tokens,
            "total_latency_ms": latency_ms,
            "estimated_cost_usd": telemetry.get("estimated_cost_usd"),
        },
        "raw_output_or_error": runner_result.get(
            "raw_output_or_error", raw_result.get("raw_output_or_error", "")
        ),
    }


app = FastAPI(title="CodeCraft Modernization & Verification API", version="0.1.0")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.on_event("startup")
def on_startup() -> None:
    init_db()


class TranslateRequest(BaseModel):
    cobol_code: str = Field(..., min_length=1, description="Raw COBOL source (.cbl) contents")
    cobol_ground_truth_output: str = Field(..., description="Expected GnuCOBOL ground-truth output")
    test_dat_content: str | None = Field(default=None, description="Optional test .dat fixture contents")
    max_repair_retries: int = Field(default=2, ge=0, le=10)


class VerifyRequest(BaseModel):
    java_code: str | None = Field(default=None, description="Java ModernizedBatch source code to verify")
    run_id: str | None = Field(default=None, description="Existing run_id to re-verify")
    cobol_ground_truth_output: str = Field(default="", description="Expected GnuCOBOL ground-truth output")
    test_dat_content: str | None = Field(default=None, description="Optional test .dat fixture contents")


class ReviewRequest(BaseModel):
    run_id: str = Field(..., min_length=1)
    action: Literal["approve", "edit", "reject"]
    edited_java_code: str | None = Field(default=None)
    reviewer_note: str | None = Field(default=None)


@app.get("/health")
def health_check() -> dict[str, str]:
    return {"status": "ok"}


@app.post("/translate")
def translate_endpoint(req: TranslateRequest) -> dict[str, Any]:
    runner_fn = resolve_runner(
        cobol_ground_truth_output=req.cobol_ground_truth_output,
        test_dat_content=req.test_dat_content,
    )

    retry_events: list[dict[str, Any]] = []

    def instrumented_runner(java_code: str) -> dict[str, Any]:
        outcome = runner_fn(java_code)
        retry_events.append(
            {
                "attempt_number": len(retry_events) + 1,
                "compiled": bool(outcome.get("compiled", False)),
                "parity_rate": float(outcome.get("parity_rate", 0.0) or 0.0),
                "mismatch_count": len(outcome.get("mismatches") or []),
                "error_summary": ""
                if outcome.get("compiled")
                else str(outcome.get("raw_output_or_error", ""))[:500],
            }
        )
        return outcome

    try:
        raw_result = run_verified_pipeline(
            cobol_code=req.cobol_code,
            cobol_ground_truth_output=req.cobol_ground_truth_output,
            execute_and_diff_fn=instrumented_runner,
            max_repair_retries=req.max_repair_retries,
        )
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Translation pipeline failed: {exc}") from exc

    ui_payload = normalize_ui_payload(raw_result, cobol_code=req.cobol_code)
    retries_used = max(0, len(retry_events) - 1)
    run_id = log_pipeline_run(
        result=ui_payload,
        mode="verified",
        retries_used=retries_used,
        retry_events=retry_events,
    )
    ui_payload["run_id"] = run_id
    return ui_payload


@app.post("/verify")
def verify_endpoint(req: VerifyRequest) -> dict[str, Any]:
    java_code = req.java_code
    existing_run: dict[str, Any] | None = None

    if req.run_id:
        existing_run = get_run(req.run_id)
        if not existing_run:
            raise HTTPException(status_code=404, detail=f"Run '{req.run_id}' not found")
        if not java_code:
            java_code = existing_run.get("java_code", "")

    if not java_code:
        raise HTTPException(status_code=400, detail="Provide either java_code or a valid run_id")

    runner_fn = resolve_runner(
        cobol_ground_truth_output=req.cobol_ground_truth_output,
        test_dat_content=req.test_dat_content,
    )
    outcome = runner_fn(java_code)

    compiled = bool(outcome.get("compiled", False))
    parity_rate = float(outcome.get("parity_rate", 0.0) or 0.0)
    mismatches = outcome.get("mismatches") or []
    status = "verified" if (compiled and parity_rate >= 100.0) else "unverified_needs_review"

    return {
        "run_id": req.run_id,
        "compiled": compiled,
        "status": status,
        "parity_rate": parity_rate,
        "mismatches": mismatches,
        "diff_mismatches": mismatches,
        "raw_output_or_error": outcome.get("raw_output_or_error", ""),
    }


@app.post("/review")
def review_endpoint(req: ReviewRequest) -> dict[str, Any]:
    if req.action == "edit" and req.edited_java_code is None:
        raise HTTPException(status_code=400, detail="edited_java_code is required when action is 'edit'")

    try:
        updated = record_review_decision(
            run_id=req.run_id,
            action=req.action,
            edited_java_code=req.edited_java_code,
            reviewer_note=req.reviewer_note,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    if not updated:
        raise HTTPException(status_code=404, detail=f"Run '{req.run_id}' not found")

    return updated


@app.get("/runs")
def get_runs_endpoint(limit: int = 50) -> list[dict[str, Any]]:
    return list_runs(limit=limit)


@app.get("/runs/{run_id}")
def get_single_run_endpoint(run_id: str) -> dict[str, Any]:
    run_data = get_run(run_id)
    if not run_data:
        raise HTTPException(status_code=404, detail=f"Run '{run_id}' not found")
    return run_data