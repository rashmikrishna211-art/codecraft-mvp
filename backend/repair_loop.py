import json
from typing import Callable
from google import genai
from backend.gemini_engine import (
    call_gemini_with_backoff,
    generate_initial_translation,
)


def run_verified_pipeline(
    cobol_code: str,
    cobol_ground_truth_output: str,
    execute_and_diff_fn: Callable[[str], dict],
    max_repair_retries: int = 2,
) -> dict:
    """
    Runs Attempt 0 (Baseline single-shot) + up to `max_repair_retries` verification repair loops.
    `execute_and_diff_fn(java_code)` must return a dict with keys:
      - compiled (bool)
      - parity_rate (float)
      - mismatches (list[dict])
      - raw_output_or_error (str)
    """
    client = genai.Client()
    history = []
    total_prompt_tokens = 0
    total_output_tokens = 0
    total_latency_ms = 0.0

    # Attempt 0: Baseline Single-Shot Translation
    artifact, metrics, numbered_cobol = generate_initial_translation(cobol_code)
    total_prompt_tokens += metrics["prompt_tokens"]
    total_output_tokens += metrics["output_tokens"]
    total_latency_ms += metrics["latency_ms"]

    eval_res = execute_and_diff_fn(artifact.java_code)
    baseline_parity = eval_res["parity_rate"]

    history.append({
        "attempt": 0,
        "stage": "baseline_single_shot",
        "compiled": eval_res["compiled"],
        "parity_rate": eval_res["parity_rate"],
        "mismatches": eval_res["mismatches"],
        "metrics": metrics,
    })

    # Bounded Verification & Repair Loop
    repair_system_instruction = (
        "You are fixing a Java 17+ `ModernizedBatch` translation that failed behavioral parity against GnuCOBOL. "
        "Inspect the exact record-level output mismatch, fix the rounding, truncation, overflow, or fixed-width padding bug "
        "using `java.math.BigDecimal`, and return the complete updated `TranslationArtifact` JSON."
    )

    for retry_idx in range(1, max_repair_retries + 1):
        if eval_res["compiled"] and eval_res["parity_rate"] == 100.0:
            break

        repair_prompt = (
            f"Original Line-Numbered COBOL:\n{numbered_cobol}\n\n"
            f"Your Previous Java Code:\n```java\n{artifact.java_code}\n```\n\n"
            f"Verification Failure Details:\n{json.dumps(eval_res['mismatches'], indent=2)}\n\n"
            f"Expected GnuCOBOL Output:\n{cobol_ground_truth_output}\n\n"
            f"Actual Java Output / Compiler Error:\n{eval_res['raw_output_or_error']}\n\n"
            "Patch `java_code` to achieve 100% byte-for-byte output parity."
        )

        artifact, metrics = call_gemini_with_backoff(client, repair_system_instruction, repair_prompt)
        total_prompt_tokens += metrics["prompt_tokens"]
        total_output_tokens += metrics["output_tokens"]
        total_latency_ms += metrics["latency_ms"]

        eval_res = execute_and_diff_fn(artifact.java_code)
        history.append({
            "attempt": retry_idx,
            "stage": f"repair_attempt_{retry_idx}",
            "compiled": eval_res["compiled"],
            "parity_rate": eval_res["parity_rate"],
            "mismatches": eval_res["mismatches"],
            "metrics": metrics,
        })

    is_verified = eval_res["compiled"] and eval_res["parity_rate"] == 100.0

    return {
        "status": "verified" if is_verified else "unverified_needs_review",
        "baseline_parity": baseline_parity,
        "final_parity": eval_res["parity_rate"],
        "attempts_used": len(history),
        "numbered_cobol": numbered_cobol,
        "java_code": artifact.java_code,
        "business_rules": [r.model_dump() for r in artifact.business_rules],
        "traceability": [t.model_dump() for t in artifact.traceability],
        "assumptions": artifact.assumptions,
        "diff_mismatches": eval_res["mismatches"],
        "attempt_history": history,
        "telemetry": {
            "total_prompt_tokens": total_prompt_tokens,
            "total_output_tokens": total_output_tokens,
            "total_latency_ms": round(total_latency_ms, 2),
        },
    }