from backend.gemini_engine import generate_initial_translation
from backend.repair_loop import run_verified_pipeline

sample_cobol = """       IDENTIFICATION DIVISION.
       PROGRAM-ID. MINI.
       DATA DIVISION.
       WORKING-STORAGE SECTION.
       01 WS-A PIC 9(3)V99 VALUE 10.55.
       01 WS-B PIC 9(3)V9 VALUE ZEROS.
       PROCEDURE DIVISION.
           COMPUTE WS-B = WS-A.
           DISPLAY WS-B.
           STOP RUN."""

# 1. Test initial translation
artifact, metrics, numbered = generate_initial_translation(sample_cobol)
print("Metrics:", metrics)
print("Rules:", [r.model_dump() for r in artifact.business_rules])
print("Traceability:", [t.model_dump() for t in artifact.traceability])

# 2. Test repair loop using a mock runner that simulates a mismatch on Attempt 0 and a pass on Attempt 1
call_count = {"n": 0}


def mock_runner(java_code: str) -> dict:
    call_count["n"] += 1
    if call_count["n"] == 1:
        return {
            "compiled": True,
            "parity_rate": 0.0,
            "mismatches": [{"record": 1, "expected": "010.5", "actual": "010.6"}],
            "raw_output_or_error": "010.6",
        }
    return {
        "compiled": True,
        "parity_rate": 100.0,
        "mismatches": [],
        "raw_output_or_error": "010.5",
    }


result = run_verified_pipeline(sample_cobol, "010.5", mock_runner, max_repair_retries=2)
print("Pipeline Status:", result["status"])
print("Baseline -> Final Parity:", result["baseline_parity"], "->", result["final_parity"])
print("Total Telemetry:", result["telemetry"])