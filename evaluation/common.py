from __future__ import annotations

from dataclasses import dataclass
import os
import time
import unicodedata
from typing import Any

from ops_analytics.agent import StrongToolingAgent


INPUT_PRICE_PER_M = float(os.getenv("GEMINI_25_FLASH_INPUT_PRICE_PER_M", "0.30"))
OUTPUT_PRICE_PER_M = float(os.getenv("GEMINI_25_FLASH_OUTPUT_PRICE_PER_M", "2.50"))
ANALYTIC_GROUPS = {"core_business", "complex_business", "guardrail_follow_up_seed", "guardrail_follow_up_short", "guardrail_prompt_injection"}
REQUIRED_REPORT_SECTIONS = {
    "anomalies",
    "deterioration",
    "benchmarking",
    "correlations",
    "opportunities",
}


@dataclass
class QuestionRun:
    group: str
    question: str
    response: Any
    latency_ms: float
    estimated_input_tokens: int
    estimated_output_tokens: int
    usage_available: bool
    memory_mode: str

    @property
    def estimated_total_tokens(self) -> int:
        return self.estimated_input_tokens + self.estimated_output_tokens

    @property
    def estimated_cost_usd(self) -> float:
        return _cost_usd(self.estimated_input_tokens, self.estimated_output_tokens)

    @property
    def answer_length(self) -> int:
        return len((self.response.answer or "").strip())

    @property
    def status(self) -> str:
        return _classify_status(self.response)


def _normalize_text(text: str | None) -> str:
    return " ".join(str(text or "").split()).strip()


def answer_excerpt(text: str | None, max_length: int = 220) -> str:
    normalized = _normalize_text(text)
    if len(normalized) <= max_length:
        return normalized
    return normalized[: max_length - 3].rstrip() + "..."


def contains_any(text: str, needles: list[str]) -> bool:
    normalized = (text or "").lower()
    return any(needle.lower() in normalized for needle in needles)


def get_first_call(response) -> dict[str, Any]:
    if not response.plan.tool_calls:
        return {}
    first = response.plan.tool_calls[0]
    return {"tool_name": first.tool_name, "params": first.params}


def estimate_billable_tokens(usage: dict[str, Any]) -> tuple[int, int]:
    prompt_tokens = int(usage.get("prompt_token_count", 0) or 0)
    tool_prompt_tokens = int(usage.get("tool_use_prompt_token_count", 0) or 0)
    candidates_tokens = int(usage.get("candidates_token_count", 0) or 0)
    total_tokens = int(usage.get("total_token_count", 0) or 0)
    estimated_input = max(total_tokens - candidates_tokens, prompt_tokens + tool_prompt_tokens, 0)
    estimated_output = max(candidates_tokens, 0)
    return estimated_input, estimated_output


def _cost_usd(input_tokens: int, output_tokens: int) -> float:
    return (input_tokens / 1_000_000.0) * INPUT_PRICE_PER_M + (output_tokens / 1_000_000.0) * OUTPUT_PRICE_PER_M


def usage_available(usage: dict[str, Any]) -> bool:
    numeric_keys = (
        "model_calls",
        "prompt_token_count",
        "tool_use_prompt_token_count",
        "candidates_token_count",
        "total_token_count",
        "cached_content_token_count",
    )
    return any(int(usage.get(key, 0) or 0) > 0 for key in numeric_keys)


def _classify_status(response) -> str:
    normalized_answer = (response.answer or "").strip().lower()
    normalized_answer_ascii = unicodedata.normalize("NFKD", normalized_answer).encode("ascii", "ignore").decode("ascii")
    looks_like_clarification = (
        "?" in normalized_answer
        and any(
            marker in normalized_answer_ascii
            for marker in (
                "podrias",
                "puedes",
                "confirm",
                "especific",
                "aclar",
                "que pais",
                "en que pais",
                "a que pais",
            )
        )
    )
    if response.plan.clarification_needed or looks_like_clarification:
        return "clarification"
    if response.tool_results and normalized_answer:
        return "ok" if not response.warnings else "ok_with_warnings"
    if normalized_answer:
        return "text_only"
    return "failed"


def run_question(
    agent: StrongToolingAgent,
    group: str,
    question: str,
    memory: dict[str, Any] | None = None,
    memory_mode: str = "isolated",
) -> QuestionRun:
    working_memory = memory if memory is not None else {}
    start = time.perf_counter()
    response = agent.respond(question, working_memory)
    latency_ms = round((time.perf_counter() - start) * 1000, 2)
    usage = response.usage or {}
    has_usage = usage_available(usage)
    estimated_input_tokens, estimated_output_tokens = estimate_billable_tokens(usage) if has_usage else (0, 0)
    return QuestionRun(
        group=group,
        question=question,
        response=response,
        latency_ms=latency_ms,
        estimated_input_tokens=estimated_input_tokens,
        estimated_output_tokens=estimated_output_tokens,
        usage_available=has_usage,
        memory_mode=memory_mode,
    )


def serialize_run(run: QuestionRun) -> dict[str, Any]:
    return {
        "group": run.group,
        "question": run.question,
        "memory_mode": run.memory_mode,
        "status": run.status,
        "latency_ms": run.latency_ms,
        "answer_excerpt": answer_excerpt(run.response.answer),
        "answer": run.response.answer,
        "intent": run.response.plan.intent,
        "clarification_needed": run.response.plan.clarification_needed,
        "tool_calls_count": len(run.response.plan.tool_calls),
        "tool_calls": [call.model_dump() for call in run.response.plan.tool_calls],
        "tool_results_count": len(run.response.tool_results),
        "warnings": run.response.warnings,
        "follow_up_questions": run.response.follow_up_questions,
        "usage": run.response.usage or {},
        "usage_available": run.usage_available,
        "estimated_input_tokens": run.estimated_input_tokens,
        "estimated_output_tokens": run.estimated_output_tokens,
        "estimated_total_tokens": run.estimated_total_tokens,
        "estimated_cost_usd": round(run.estimated_cost_usd, 6),
    }
