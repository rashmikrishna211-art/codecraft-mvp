import os
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Callable

# Auto-detect compilers from PATH, with Windows fallbacks
COBC_BIN = shutil.which("cobc") or r"C:\msys64\ucrt64\bin\cobc.exe"
JAVAC_BIN = shutil.which("javac") or r"C:\Program Files\Microsoft\jdk-21.0.13.103-hotspot\bin\javac.exe"
JAVA_BIN = shutil.which("java") or r"C:\Program Files\Microsoft\jdk-21.0.13.103-hotspot\bin\java.exe"


def validate_inputs(cobol_code: str, input_data: str) -> None:
    """Fails fast with clear messages on empty or malformed COBOL/input files."""
    if not cobol_code or not cobol_code.strip():
        raise ValueError("COBOL source file is empty.")
    upper_code = cobol_code.upper()
    if "PROGRAM-ID" not in upper_code or "PROCEDURE DIVISION" not in upper_code:
        raise ValueError("Invalid COBOL source: missing PROGRAM-ID or PROCEDURE DIVISION.")
    if input_data is None or not input_data.strip():
        raise ValueError("Test input (.dat) file is empty.")


def run_cobol_baseline(cobol_code: str, input_data: str) -> str:
    """Compiles and executes legacy COBOL using GnuCOBOL to produce ground-truth output."""
    validate_inputs(cobol_code, input_data)

    with tempfile.TemporaryDirectory() as tmpdir:
        tmp = Path(tmpdir)
        cbl_path = tmp / "legacy.cbl"
        exe_path = tmp / ("legacy.exe" if os.name == "nt" else "legacy")
        in_path = tmp / "input.dat"
        out_path = tmp / "output.dat"

        cbl_path.write_text(cobol_code, encoding="utf-8")
        clean_input = "\n".join(line for line in input_data.splitlines() if line.strip())
        in_path.write_text(clean_input, encoding="utf-8")

        env = os.environ.copy()
        env["COB_LS_FIXED"] = "1"  # Preserve exact fixed-width PIC X trailing spaces in LINE SEQUENTIAL files
        if os.name == "nt":
            msys_gnucobol = Path(COBC_BIN).parent.parent / "share" / "gnucobol"
            if msys_gnucobol.exists():
                env.setdefault("COB_CONFIG_DIR", str(msys_gnucobol / "config"))
                env.setdefault("COB_COPY_DIR", str(msys_gnucobol / "copy"))

        comp = subprocess.run(
            [COBC_BIN, "-x", "-free", str(cbl_path), "-o", str(exe_path)],
            env=env,
            capture_output=True,
            text=True,
        )
        if comp.returncode != 0:
            raise RuntimeError(f"GnuCOBOL compilation failed:\n{comp.stderr}")

        env["IN_FILE"] = str(in_path)
        env["OUT_FILE"] = str(out_path)

        run = subprocess.run(
            [str(exe_path), str(in_path), str(out_path)],
            cwd=str(tmp),
            env=env,
            capture_output=True,
            text=True,
            timeout=10,
        )
        if run.returncode != 0:
            raise RuntimeError(f"GnuCOBOL runtime failed:\n{run.stderr}")

        if out_path.exists():
            return out_path.read_text(encoding="utf-8")
        return run.stdout


def diff_outputs(expected_output: str, actual_output: str) -> tuple[float, list[dict]]:
    """Performs exact line-by-line comparison preserving trailing spaces and fixed widths."""
    expected_lines = expected_output.splitlines()
    actual_lines = actual_output.splitlines()

    total = max(len(expected_lines), len(actual_lines), 1)
    matches = 0
    mismatches = []

    for idx in range(total):
        exp = expected_lines[idx] if idx < len(expected_lines) else "<EOF>"
        act = actual_lines[idx] if idx < len(actual_lines) else "<EOF>"
        if exp == act:
            matches += 1
        else:
            mismatches.append({
                "record": idx + 1,
                "expected": exp,
                "actual": act,
                "expected_len": len(exp) if exp != "<EOF>" else 0,
                "actual_len": len(act) if act != "<EOF>" else 0,
            })

    parity_rate = round((matches / total) * 100.0, 2)
    return parity_rate, mismatches


def make_java_runner(input_data: str, expected_output: str) -> Callable[[str], dict]:
    """
    Returns `execute_and_diff_fn(java_code)` matching Rashmi's `run_verified_pipeline()` contract:
      {"compiled": bool, "parity_rate": float, "mismatches": list[dict], "raw_output_or_error": str}
    """
    def execute_and_diff(java_code: str) -> dict:
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            java_path = tmp / "ModernizedBatch.java"
            in_path = tmp / "input.dat"
            out_path = tmp / "output.dat"

            java_path.write_text(java_code, encoding="utf-8")
            clean_input = "\n".join(line for line in input_data.splitlines() if line.strip())
            in_path.write_text(clean_input, encoding="utf-8")

            # 1. Compile Java
            comp = subprocess.run(
                [JAVAC_BIN, str(java_path)],
                cwd=str(tmp),
                capture_output=True,
                text=True,
            )
            if comp.returncode != 0:
                return {
                    "compiled": False,
                    "parity_rate": 0.0,
                    "mismatches": [{"record": 0, "error": "javac compilation failed", "details": comp.stderr}],
                    "raw_output_or_error": comp.stderr,
                }

            # 2. Run Java
            try:
                run = subprocess.run(
                    [JAVA_BIN, "-cp", str(tmp), "ModernizedBatch", str(in_path), str(out_path)],
                    cwd=str(tmp),
                    capture_output=True,
                    text=True,
                    timeout=10,
                )
            except subprocess.TimeoutExpired:
                return {
                    "compiled": False,
                    "parity_rate": 0.0,
                    "mismatches": [{"record": 0, "error": "Java execution timed out (>10s)"}],
                    "raw_output_or_error": "TimeoutExpired",
                }

            if run.returncode != 0:
                return {
                    "compiled": False,
                    "parity_rate": 0.0,
                    "mismatches": [{"record": 0, "error": "Java runtime failed", "details": run.stderr}],
                    "raw_output_or_error": run.stderr,
                }

            actual_output = out_path.read_text(encoding="utf-8") if out_path.exists() else run.stdout
            parity_rate, mismatches = diff_outputs(expected_output, actual_output)

            return {
                "compiled": True,
                "parity_rate": parity_rate,
                "mismatches": mismatches,
                "raw_output_or_error": actual_output,
            }

    return execute_and_diff


def run_java_against_ground_truth(
    java_code: str,
    cobol_ground_truth_output: str,
    test_dat_content: str = "",
) -> dict:
    """Adapter connecting Sanvi's FastAPI `resolve_runner()` to `make_java_runner()`."""
    runner = make_java_runner(
        input_data=test_dat_content,
        expected_output=cobol_ground_truth_output,
    )
    return runner(java_code)