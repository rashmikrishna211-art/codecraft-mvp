import os
import time
from google.genai import types
from google.genai.errors import APIError
from dotenv import load_dotenv
from google import genai
from google.genai import types
from pydantic import BaseModel, Field

load_dotenv()

MODEL_ID = "gemini-3.5-flash-lite"


class BusinessRule(BaseModel):
    rule_id: str = Field(description="Short rule identifier such as BR-01")
    description: str = Field(description="Plain-English description of the COBOL business rule")
    start_line: int = Field(description="1-based starting line number in COBOL source")
    end_line: int = Field(description="1-based ending line number in COBOL source")


class TracedMethod(BaseModel):
    java_method: str = Field(description="Method name in the generated Java class")
    cobol_paragraph: str = Field(description="Original COBOL paragraph or section name")
    start_line: int = Field(description="1-based starting line number in COBOL source")
    end_line: int = Field(description="1-based ending line number in COBOL source")
    requires_human_review: bool = Field(
        description="True if logic involves financial rounding, truncation, ON SIZE ERROR, REDEFINES, or GOTO"
    )
    risk_note: str = Field(description="Explanation of edge-case risk or 'None'")


class TranslationArtifact(BaseModel):
    java_code: str = Field(
        description="Complete single-file Java 17+ class named ModernizedBatch taking args[0] input file and args[1] output file"
    )
    business_rules: list[BusinessRule]
    traceability: list[TracedMethod]
    assumptions: list[str] = Field(description="Assumptions made about encoding, EOF handling, or record layout")


def add_line_numbers(cobol_code: str) -> str:
    lines = cobol_code.splitlines()
    return "\n".join(f"L{idx + 1:04d}: {line}" for idx, line in enumerate(lines))


def call_gemini_with_backoff(
    client: genai.Client,
    system_instruction: str,
    user_prompt: str,
    max_api_retries: int = 3,
) -> tuple[TranslationArtifact, dict]:
    api_key = os.getenv("GEMINI_API_KEY")
    if not api_key:
        raise ValueError("GEMINI_API_KEY is missing. Check your .env file.")

    last_error = None
    for attempt in range(max_api_retries):
        try:
            t0 = time.perf_counter()
            response = client.models.generate_content(
                model=MODEL_ID,
                contents=user_prompt,
                config=types.GenerateContentConfig(
                    system_instruction=system_instruction,
                    response_mime_type="application/json",
                    response_schema=TranslationArtifact,
                    temperature=0.1,
                ),
            )
            elapsed_ms = round((time.perf_counter() - t0) * 1000, 2)
            usage = response.usage_metadata
            metrics = {
                "model": MODEL_ID,
                "prompt_tokens": (usage.prompt_token_count or 0) if usage else 0,
                "output_tokens": (usage.candidates_token_count or 0) if usage else 0,
                "latency_ms": elapsed_ms,
                "api_retries_used": attempt,
            }
            if not response.text:
                raise RuntimeError("Empty response received from Gemini API.")
            artifact = TranslationArtifact.model_validate_json(response.text)
            return artifact, metrics
        except APIError as exc:
            last_error = exc
            # Only retry transient rate-limit (429) or server-overload (503) errors
            if exc.code not in (429, 503) or attempt == max_api_retries - 1:
                raise RuntimeError(f"Gemini API error ({exc.code}): {exc.message}") from exc
            time.sleep(2 ** attempt)

        except Exception as exc:
            # Fail fast on unexpected non-API errors (e.g., JSON parsing, missing key)
            raise RuntimeError(f"Unexpected error calling Gemini: {exc}") from exc
        

    raise RuntimeError(f"Gemini API failed after {max_api_retries} attempts: {last_error}")


def generate_initial_translation(cobol_code: str) -> tuple[TranslationArtifact, dict, str]:
    client = genai.Client()
    numbered_cobol = add_line_numbers(cobol_code)

    system_instruction = (
        "You are a mainframe-to-Java modernization compiler. "
        "Translate the line-numbered COBOL batch program into a single Java 17+ class named `ModernizedBatch` "
        "with `public static void main(String[] args)` reading input file `args[0]` and writing fixed-width output file `args[1]`.\n"
        "Rules:\n"
        "1. Never use float or double for PIC numeric fields; always use `java.math.BigDecimal`.\n"
        "2. Use `RoundingMode.DOWN` for standard COBOL COMPUTE/MOVE truncation, and `RoundingMode.HALF_UP` only when `ROUNDED` is present.\n"
        "3. Preserve exact fixed-width field widths, space padding, and implied decimal formatting (e.g., PIC 9(6)V99 outputs 8 digits without a decimal point).\n"
        "4. Link every business rule and Java method back to exact inclusive COBOL line numbers (`start_line`, `end_line`).\n"
        "5. Format `java_code` cleanly with standard multi-line Java indentation (never minify onto a single line).\n"
        "6. Set `requires_human_review = true` on any method handling rounding, truncation, `ON SIZE ERROR`, or control-flow jumps."
    )

    user_prompt = f"Analyze and translate this line-numbered COBOL batch program:\n\n{numbered_cobol}"
    artifact, metrics = call_gemini_with_backoff(client, system_instruction, user_prompt)
    return artifact, metrics, numbered_cobol