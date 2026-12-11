from pathlib import Path
from backend.runners import run_cobol_baseline, diff_outputs

SAMPLES = [
    ("Loan Truncation vs ROUNDED", "samples/loan_batch.cbl", "samples/loan_input.dat"),
    ("Payroll ON SIZE ERROR", "samples/payroll_overflow.cbl", "samples/payroll_input.dat"),
    ("Billing Tiers & Fixed Padding", "samples/billing_tiers.cbl", "samples/billing_input.dat"),
]

for title, cbl_file, dat_file in SAMPLES:
    cobol_code = Path(cbl_file).read_text(encoding="utf-8")
    input_data = Path(dat_file).read_text(encoding="utf-8")

    gt_output = run_cobol_baseline(cobol_code, input_data)
    parity, mismatches = diff_outputs(gt_output, gt_output)

    print(f"=== {title} ===")
    print(gt_output.strip())
    print(f"Self-Parity Check: {parity}% (Mismatches: {len(mismatches)})\n")