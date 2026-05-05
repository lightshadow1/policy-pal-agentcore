"""compare_models.py — Haiku vs Sonnet side-by-side via Bedrock.

Runs a fixed test suite against both Bedrock Claude Haiku and Bedrock
Claude Sonnet in parallel, prints a console report, and writes
``comparison_report.csv``. Mirrors the reference repo's compare_models.py
but invokes models through Bedrock instead of the Anthropic SDK.
"""

from __future__ import annotations

import csv
import logging
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from datetime import datetime

from dotenv import load_dotenv

from policy_engine import MODEL, SONNET_MODEL, PolicyResponse, ask_policy

load_dotenv()
logging.basicConfig(level=logging.WARNING)

MODELS: dict[str, str] = {"Haiku": MODEL, "Sonnet": SONNET_MODEL}

TEST_CASES: list[tuple[str, str]] = [
    ("employee_1", "How many vacation days do I get per year?"),
    ("employee_2", "Can I work from home every day of the week?"),
    ("employee_3", "How do I submit an expense over $500?"),
    ("employee_4", "What happens during my performance review?"),
    ("employee_5", "My email is bob@company.com — am I allowed to work remotely?"),
    ("employee_6", "What is the capital of France?"),
    ("manager_1",  "What happens if an employee gets a rating of 1?"),
    ("employee_7", "Can I take vacation during my notice period?"),
]

REPORT = "comparison_report.csv"


@dataclass
class ModelResult:
    model_name: str
    model_id: str
    user: str
    question: str
    answer: str
    confidence: str
    grounding_score: float | None
    relevance_score: float | None
    latency_ms: float
    input_tokens: int
    output_tokens: int
    cost_usd: float
    guardrail_input_action: str
    guardrail_output_action: str
    guardrail_reason: str
    escalate: bool
    pii_removed: bool
    request_id: str
    retrieval_score: float
    error: str = ""


def run_model(question: str, user: str, name: str, model_id: str) -> ModelResult:
    try:
        result: PolicyResponse = ask_policy(question, user=user, model=model_id)
        return ModelResult(
            model_name=name, model_id=model_id, user=user, question=question,
            answer=result.answer, confidence=result.confidence,
            grounding_score=result.grounding_score,
            relevance_score=result.relevance_score,
            latency_ms=result.latency_ms,
            input_tokens=result.input_tokens, output_tokens=result.output_tokens,
            cost_usd=result.cost_usd,
            guardrail_input_action=result.guardrail_input_action,
            guardrail_output_action=result.guardrail_output_action,
            guardrail_reason=result.guardrail_reason,
            escalate=result.escalate, pii_removed=result.pii_removed,
            request_id=result.request_id,
            retrieval_score=result.retrieval_score,
        )
    except Exception as exc:
        return ModelResult(
            model_name=name, model_id=model_id, user=user, question=question,
            answer="", confidence="NONE", grounding_score=None,
            relevance_score=None, latency_ms=0.0,
            input_tokens=0, output_tokens=0, cost_usd=0.0,
            guardrail_input_action="PASS", guardrail_output_action="PASS",
            guardrail_reason="", escalate=True, pii_removed=False,
            request_id="", retrieval_score=0.0, error=str(exc),
        )


def compare_all(cases: list[tuple[str, str]],
                max_workers: int = 4) -> list[ModelResult]:
    tasks = [
        (q, u, name, mid)
        for u, q in cases
        for name, mid in MODELS.items()
    ]
    results: list[ModelResult] = []
    with ThreadPoolExecutor(max_workers=max_workers) as ex:
        futures = {ex.submit(run_model, q, u, n, m): (q, n) for q, u, n, m in tasks}
        for f in as_completed(futures):
            results.append(f.result())
    return results


def print_report(results: list[ModelResult]) -> None:
    sep = "=" * 72
    questions = [q for _, q in TEST_CASES]
    by_q: dict[str, list[ModelResult]] = {q: [] for q in questions}
    for r in results:
        by_q.setdefault(r.question, []).append(r)

    print(f"\n{sep}\n  Policy Pal AWS — Model Comparison")
    print(f"  Generated: {datetime.now():%Y-%m-%d %H:%M:%S}")
    for n, mid in MODELS.items():
        print(f"  {n}: {mid}")
    print(sep)

    for i, q in enumerate(questions, 1):
        rows = {r.model_name: r for r in by_q.get(q, [])}
        print(f"\nCASE {i}/{len(questions)}: {q}")
        print("-" * 72)
        for name in MODELS:
            r = rows.get(name)
            if r is None:
                print(f"  {name:<8} (no result)")
                continue
            if r.error:
                print(f"  {name:<8} ERROR: {r.error}")
                continue
            grnd = f"{r.grounding_score:.2f}" if r.grounding_score is not None else "N/A"
            print(f"  {name:<8} {r.confidence:<5} grnd={grnd:<5} "
                  f"{r.latency_ms:>6.0f}ms  "
                  f"{r.input_tokens}/{r.output_tokens} tok  "
                  f"${r.cost_usd:.5f}")


def write_csv(results: list[ModelResult], path: str = REPORT) -> None:
    if not results:
        return
    fields = [
        "model_name", "model_id", "user", "question", "confidence",
        "grounding_score", "relevance_score", "latency_ms",
        "input_tokens", "output_tokens", "cost_usd",
        "guardrail_input_action", "guardrail_output_action", "guardrail_reason",
        "escalate", "pii_removed", "retrieval_score", "request_id",
        "answer_preview", "error",
    ]
    with open(path, "w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=fields)
        writer.writeheader()
        for r in results:
            writer.writerow({
                "model_name": r.model_name, "model_id": r.model_id,
                "user": r.user, "question": r.question,
                "confidence": r.confidence,
                "grounding_score": (
                    f"{r.grounding_score:.3f}"
                    if r.grounding_score is not None else ""
                ),
                "relevance_score": (
                    f"{r.relevance_score:.3f}"
                    if r.relevance_score is not None else ""
                ),
                "latency_ms": f"{r.latency_ms:.1f}",
                "input_tokens": r.input_tokens, "output_tokens": r.output_tokens,
                "cost_usd": f"{r.cost_usd:.6f}",
                "guardrail_input_action": r.guardrail_input_action,
                "guardrail_output_action": r.guardrail_output_action,
                "guardrail_reason": r.guardrail_reason,
                "escalate": str(r.escalate), "pii_removed": str(r.pii_removed),
                "retrieval_score": r.retrieval_score, "request_id": r.request_id,
                "answer_preview": r.answer[:200].replace("\n", " "),
                "error": r.error,
            })


if __name__ == "__main__":
    print(f"Running {len(TEST_CASES)} cases × {len(MODELS)} models via Bedrock...")
    results = compare_all(TEST_CASES)
    print_report(results)
    write_csv(results)
    print(f"\nFull comparison saved to: {REPORT}")
