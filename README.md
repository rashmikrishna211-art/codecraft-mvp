# CodeCraft — Execution-Verified COBOL-to-Java Modernization Workbench

CodeCraft translates legacy COBOL batch programs into Java 17+ (`BigDecimal`) with **byte-level behavioral verification** against compiled GnuCOBOL ground truth, bounded execution-guided self-repair, line-level traceability, and human-in-the-loop reviewer sign-off.

## Architecture

    COBOL (.cbl) + Test Input (.dat)
            │
            ├──► GnuCOBOL Compiler (`cobc -x -free`) ──► Ground-Truth Output (.out)
            │
            └──► Gemini Structured Engine (`gemini-3.5-flash-lite`)
                         │
                         ▼
                 Java 17+ (`ModernizedBatch.java`)
                         │
                         ▼
                 `javac` + `java` Execution Harness ──► Record-by-Record Diff
                         │
                         ├── Mismatch / Compile Error ──► Bounded Repair Loop (up to N retries)
                         └── 100% Parity ──► SQLite Audit Log + React Reviewer Workbench

## Benchmark Results (Baseline vs. Verified Pipeline)

Evaluated across 3 mainframe batch fixtures (`billing_tiers`, `loan_batch`, `payroll_overflow`) via `python eval/benchmark.py --fixtures-dir samples`:

| Fixture | Arm | Status | Final Parity | Tokens (Total) | Latency (ms) | Est. Cost (USD) |
| :--- | :--- | :--- | :---: | :---: | :---: | :---: |
| `billing_tiers` | Baseline (1-shot) | `unverified_needs_review` | 0.00% | 2,925 | 3,953.8 | $0.004204 |
| `billing_tiers` | **Verified Pipeline** | **`verified`** | **100.00%** | 10,759 | 14,214.4 | $0.012228 |
| `loan_batch` | Baseline (1-shot) | `verified` | 100.00% | 2,662 | 3,529.4 | $0.003830 |
| `loan_batch` | **Verified Pipeline** | **`verified`** | **100.00%** | 10,088 | 9,273.3 | $0.010427 |
| `payroll_overflow` | Baseline (1-shot) | `verified` | 100.00% | 2,930 | 4,132.2 | $0.004304 |
| `payroll_overflow` | **Verified Pipeline** | **`verified`** | **100.00%** | 2,626 | 3,724.5 | $0.003544 |
| **Summary Average** | **Baseline / Verified** | **2/3 → 3/3 Verified** | **66.67% → 100.00%** | **2,839 → 7,824** | **3,871.8 → 9,070.7** | **$0.0123 → $0.0262** |

## Quickstart

### Prerequisites
- Python 3.11+, Node.js 18+, Java JDK 17+ (`javac`, `java`), and GnuCOBOL (`cobc`)
- `GEMINI_API_KEY` set in `.env`

### 1. Start FastAPI Backend
    python -m venv .venv
    source .venv/bin/activate  # Windows: .\.venv\Scripts\Activate.ps1
    pip install -r requirements.txt
    uvicorn backend.main:app --reload

### 2. Start React Reviewer Workbench
    cd frontend
    npm install
    npm run dev

### 3. Run Reproducible Evaluation Benchmark
    python eval/benchmark.py --fixtures-dir samples --out eval/report.json