from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path
from typing import Any

# Ensure repository root is importable when running `python eval/benchmark.py`
REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from backend.db import estimate_cost_usd, log_pipeline_run  # noqa: E402
from backend.main import resolve_runner  # noqa: E402
from backend.repair_loop import run_verified_pipeline  # noqa: E402

SAMPLE_FIXTURES: list[dict[str, str]] = [
    {
        "name": "batch_interest_calc",
        "cobol_code": """       IDENTIFICATION DIVISION.
       PROGRAM-ID. BATCHINT.
       DATA DIVISION.
       WORKING-STORAGE SECTION.
       01 WS-BALANCE PIC 9(7)V99 VALUE 0001000.00.
       01 WS-RATE    PIC V999    VALUE .050.
       01 WS-INT     PIC 9(7)V99 VALUE ZERO.
       PROCEDURE DIVISION.
       MAIN-PARA.
           COMPUTE WS-INT ROUNDED = WS-BALANCE * WS-RATE.
           DISPLAY WS-INT.
           STOP RUN.
""",
        "ground_truth": "0000050.00\n",
    }
]


def discover_fixtures(fixtures_dir: Path | None) -> list[dict[str, str]]:
    if not fixtures_dir or not fixtures_dir.exists():
        return SAMPLE_FIXTURES

    cases: list[dict[str, str]] = []
    for cbl_path in sorted(fixtures_dir.glob("*.cbl")):
        stem = cbl_path.stem
        out_path = fixtures_dir / f"{stem}.out"
        if not out_path.exists():
            out_path = fixtures_dir / f"{stem}.expected"
        if out_path.exists():
            dat_path = fixtures_dir / f"{stem}.dat"
            cases.append(
                {
                    "name": stem,
                    "cobol_code": cbl_path.read_text(encoding="utf-8"),
                    "ground_truth": out_path.read_text(encoding="utf-8"),
                    "test_dat": dat_path.read_text(encoding="utf-8") if dat_path.exists() else "",
                }
            )
    return cases or SAMPLE_FIXTURES


def _run_single_arm(
    case: dict[str, str],
    arm_name: str,
    max_retries: int,
    persist_db: bool,
) -> dict[str, Any]:
    runner_fn = resolve_runner(
        cobol_ground_truth_output=case["ground_truth"],
        test_dat_content=case.get("test_dat") or None,
    )

    t0 = time.perf_counter()
    result = run_verified_pipeline(
        cobol_code=case["cobol_code"],
        cobol_ground_truth_output=case["ground_truth"],
        execute_and_diff_fn=runner_fn,
        max_repair_retries=max_retries,
    )
    elapsed_ms = (time.perf_counter() - t0) * 1000.0

    telemetry = dict(result.get("telemetry") or {})
    prompt_tokens = int(telemetry.get("total_prompt_tokens", telemetry.get("prompt_tokens", 0)) or 0)
    output_tokens = int(telemetry.get("total_output_tokens", telemetry.get("output_tokens", 0)) or 0)
    reported_latency_ms = float(telemetry.get("total_latency_ms", telemetry.get("latency_ms", 0.0)) or 0.0)
    latency_ms = reported_latency_ms if reported_latency_ms > 0 else round(elapsed_ms, 2)
    cost_usd = estimate_cost_usd(prompt_tokens, output_tokens)

    telemetry.update(
        {
            "total_prompt_tokens": prompt_tokens,
            "total_output_tokens": output_tokens,
            "total_latency_ms": latency_ms,
            "estimated_cost_usd": cost_usd,
        }
    )
    result["telemetry"] = telemetry

    run_id = None
    if persist_db:
        run_id = log_pipeline_run(result=result, mode=f"benchmark_{arm_name}", retries_used=max_retries)

    return {
        "fixture": case["name"],
        "arm": arm_name,
        "run_id": run_id,
        "status": result.get("status", "unverified_needs_review"),
        "baseline_parity": float(result.get("baseline_parity", 0.0) or 0.0),
        "final_parity": float(result.get("final_parity", 0.0) or 0.0),
        "prompt_tokens": prompt_tokens,
        "output_tokens": output_tokens,
        "total_tokens": prompt_tokens + output_tokens,
        "latency_ms": latency_ms,
        "estimated_cost_usd": cost_usd,
        "mismatch_count": len(result.get("diff_mismatches") or []),
    }


def run_benchmark(
    fixtures_dir: Path | None = None,
    max_repair_retries: int = 2,
    persist_db: bool = True,
) -> dict[str, Any]:
    cases = discover_fixtures(fixtures_dir)
    rows: list[dict[str, Any]] = []

    for case in cases:
        baseline_row = _run_single_arm(case, arm_name="baseline", max_retries=0, persist_db=persist_db)
        verified_row = _run_single_arm(
            case,
            arm_name="verified_pipeline",
            max_retries=max_repair_retries,
            persist_db=persist_db,
        )
        rows.extend([baseline_row, verified_row])

    baseline_rows = [r for r in rows if r["arm"] == "baseline"]
    verified_rows = [r for r in rows if r["arm"] == "verified_pipeline"]

    def _avg(items: list[dict[str, Any]], key: str) -> float:
        return round(sum(float(x[key]) for x in items) / max(1, len(items)), 4)

    summary = {
        "fixtures_evaluated": len(cases),
        "baseline": {
            "avg_final_parity": _avg(baseline_rows, "final_parity"),
            "verified_count": sum(1 for r in baseline_rows if r["status"] == "verified"),
            "avg_tokens": _avg(baseline_rows, "total_tokens"),
            "avg_latency_ms": _avg(baseline_rows, "latency_ms"),
            "total_cost_usd": round(sum(float(r["estimated_cost_usd"]) for r in baseline_rows), 8),
        },
        "verified_pipeline": {
            "avg_final_parity": _avg(verified_rows, "final_parity"),
            "verified_count": sum(1 for r in verified_rows if r["status"] == "verified"),
            "avg_tokens": _avg(verified_rows, "total_tokens"),
            "avg_latency_ms": _avg(verified_rows, "latency_ms"),
            "total_cost_usd": round(sum(float(r["estimated_cost_usd"]) for r in verified_rows), 8),
        },
        "rows": rows,
    }
    return summary


def print_report(summary: dict[str, Any]) -> None:
    print("\n=== CodeCraft Benchmark: Baseline vs. Verified Pipeline ===")
    header = (
        f"{'Fixture':<22} | {'Arm':<17} | {'Status':<23} | "
        f"{'Parity %':>8} | {'Tokens':>7} | {'Latency(ms)':>11} | {'Cost ($)':>10}"
    )
    print(header)
    print("-" * len(header))
    for r in summary["rows"]:
        print(
            f"{r['fixture']:<22} | {r['arm']:<17} | {r['status']:<23} | "
            f"{r['final_parity']:>8.2f} | {r['total_tokens']:>7d} | "
            f"{r['latency_ms']:>11.1f} | {r['estimated_cost_usd']:>10.6f}"
        )

    b = summary["baseline"]
    v = summary["verified_pipeline"]
    print("\n--- Summary Averages / Totals ---")
    print(
        f"Baseline          -> Parity: {b['avg_final_parity']:.2f}% | "
        f"Verified: {b['verified_count']}/{summary['fixtures_evaluated']} | "
        f"Avg Tokens: {b['avg_tokens']:.1f} | Avg Latency: {b['avg_latency_ms']:.1f} ms | "
        f"Total Cost: ${b['total_cost_usd']:.6f}"
    )
    print(
        f"Verified Pipeline -> Parity: {v['avg_final_parity']:.2f}% | "
        f"Verified: {v['verified_count']}/{summary['fixtures_evaluated']} | "
        f"Avg Tokens: {v['avg_tokens']:.1f} | Avg Latency: {v['avg_latency_ms']:.1f} ms | "
        f"Total Cost: ${v['total_cost_usd']:.6f}"
    )


def main() -> None:
    parser = argparse.ArgumentParser(description="Benchmark Baseline vs. Verified Pipeline")
    parser.add_argument(
        "--fixtures-dir", type=Path, default=None, help="Directory with .cbl and .out/.expected files"
    )
    parser.add_argument("--max-retries", type=int, default=2, help="Max repair retries for verified pipeline")
    parser.add_argument("--no-db", action="store_true", help="Do not write benchmark runs to SQLite")
    parser.add_argument("--out", type=Path, default=None, help="Optional path to write JSON benchmark report")
    args = parser.parse_args()

    summary = run_benchmark(
        fixtures_dir=args.fixtures_dir,
        max_repair_retries=args.max_retries,
        persist_db=not args.no_db,
    )
    print_report(summary)

    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(json.dumps(summary, indent=2), encoding="utf-8")
        print(f"\nSaved JSON report to {args.out}")


if __name__ == "__main__":
    main()