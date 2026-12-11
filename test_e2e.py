from pathlib import Path
from backend.runners import run_cobol_baseline, make_java_runner
from backend.repair_loop import run_verified_pipeline

cobol_code = Path("samples/loan_batch.cbl").read_text(encoding="utf-8")
input_data = Path("samples/loan_input.dat").read_text(encoding="utf-8")

# 1. Execute real GnuCOBOL ground truth
ground_truth = run_cobol_baseline(cobol_code, input_data)
print("=== Real GnuCOBOL Ground Truth ===")
print(ground_truth.strip())

# 2. Run Gemini translation + Java compilation/execution + bounded repair loop
java_runner = make_java_runner(input_data, ground_truth)
result = run_verified_pipeline(cobol_code, ground_truth, java_runner, max_repair_retries=2)

print("\n=== End-to-End Verification Result ===")
print("Status:", result["status"])
print("Baseline -> Final Parity:", f"{result['baseline_parity']}% -> {result['final_parity']}%")
print("Attempts Used:", result["attempts_used"])
print("Mismatches:", result["diff_mismatches"])
print("Telemetry:", result["telemetry"])