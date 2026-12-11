// Offline sample result so the UI can be built/tested without Gemini or the runner.
export const DEMO = {
  run_id: null, status: "verified", baseline_parity: 0, final_parity: 100,
  numbered_cobol: ["       IDENTIFICATION DIVISION.","       PROGRAM-ID. MINI.","       DATA DIVISION.","       WORKING-STORAGE SECTION.","       01 WS-A PIC 9(3)V99 VALUE 10.55.","       01 WS-B PIC 9(3)V9 VALUE ZEROS.","       PROCEDURE DIVISION.","           COMPUTE WS-B = WS-A.","           DISPLAY WS-B.","           STOP RUN."].map((l,i)=>`L${String(i+1).padStart(4,"0")}: ${l}`).join("\n"),
  java_code: 'import java.math.*;\npublic class ModernizedBatch {\n  static void computeB(BigDecimal a){\n    BigDecimal b = a.setScale(1, RoundingMode.DOWN); // COBOL truncates\n    System.out.println(String.format("%04d", b.unscaledValue()));\n  }\n  public static void main(String[] args){ computeB(new BigDecimal("10.55")); }\n}',
  business_rules: [{ rule_id: "BR-01", description: "WS-B receives WS-A truncated (not rounded) to one decimal place.", start_line: 8, end_line: 8 }],
  traceability: [{ java_method: "computeB", cobol_paragraph: "MAIN (COMPUTE)", start_line: 8, end_line: 9, requires_human_review: true, risk_note: "Implicit truncation: 10.55 → 10.5, not 10.6." }],
  diff_mismatches: [], assumptions: ["Output is zero-padded 4 digits with implied decimal."],
  attempt_history: [{ stage: "baseline_single_shot", compiled: true, parity_rate: 0 }, { stage: "repair_attempt_1", compiled: true, parity_rate: 100 }],
  telemetry: { total_prompt_tokens: 2140, total_output_tokens: 960, total_latency_ms: 7420, estimated_cost_usd: 0.0021 },
  raw_output_or_error: "0105", cobol_ground_truth_output: "0105",
};
