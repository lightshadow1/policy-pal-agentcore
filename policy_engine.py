"""policy_engine.py — AWS-native pipeline orchestration.

Same 8-step pipeline as the policy-pal reference repo, with AWS backends:
    1. Scrub PII via Comprehend
    2. Apply input guardrail (Bedrock Guardrails)
    3. Retrieve from Bedrock Knowledge Base
    4. Invoke Claude Haiku via Bedrock with guardrailIdentifier
    5. Apply output guardrail (parse Bedrock response)
    6. Compute local grounding_score and relevance_score
    7. Calculate cost from token usage
    8. Write to DynamoDB audit table

PolicyResponse field names match policy-pal-reference exactly so the
Streamlit UI is a drop-in replacement.
"""

from __future__ import annotations

import json
import logging
import os
import re
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime

import boto3
from botocore.exceptions import ClientError
from dotenv import load_dotenv

# Load .env BEFORE the local imports — retriever.py / guardrails.py / audit.py
# read env vars at module import time, so .env must be applied first.
load_dotenv()

from audit import write_audit_log  # noqa: E402
from guardrails import (  # noqa: E402
    GuardrailAction,
    GuardrailResult,
    apply_input_guardrail,
    apply_output_guardrail,
)
import memory_client  # noqa: E402  (env-driven; depends on .env load above)
from pii_scrubber import scrub  # noqa: E402
from retriever import PolicyChunk, retrieve  # noqa: E402

logger = logging.getLogger(__name__)

# ── Config ────────────────────────────────────────────────────────────────────
AWS_REGION = os.getenv("AWS_REGION", "us-east-1")
MODEL = os.getenv(
    "BEDROCK_MODEL_ID", "us.anthropic.claude-haiku-4-5-20251001-v1:0"
)
SONNET_MODEL = os.getenv(
    "BEDROCK_SONNET_MODEL_ID", "us.anthropic.claude-sonnet-4-5-20250929-v1:0"
)
GUARDRAIL_ID = os.getenv("BEDROCK_GUARDRAIL_ID", "")
GUARDRAIL_VERSION = os.getenv("BEDROCK_GUARDRAIL_VERSION", "DRAFT")
MAX_TOKENS = 600

_PRICING: dict[str, dict[str, float]] = {
    "haiku":  {"input": 0.80,  "output": 4.00},
    "sonnet": {"input": 3.00,  "output": 15.00},
}


_bedrock_runtime = None


def _get_bedrock():
    global _bedrock_runtime
    if _bedrock_runtime is None:
        _bedrock_runtime = boto3.client("bedrock-runtime", region_name=AWS_REGION)
    return _bedrock_runtime


# ── Context builder (KB chunk + episodic precedents) ─────────────────────────

def _build_context(policy_chunk: str, precedents: list[dict]) -> str:
    """Combine retrieved precedents (in-context examples) with the KB chunk.

    Layout:

        <past-precedents>
        Past similar Q&As that may help ground your answer:
        - <episode 1 text>
        - <episode 2 text>
        </past-precedents>

        <policy>
        <kb chunk verbatim>
        </policy>

    Precedents are supporting evidence; the KB chunk remains the primary
    grounding source. When ``precedents`` is empty we pass the chunk
    verbatim — no wrapper, so existing prompt-engineering invariants
    don't change for the no-memory path.
    """
    if not precedents:
        return policy_chunk
    prec_lines = "\n".join(
        f"- {p.get('text', '').strip()}" for p in precedents if p.get("text")
    )
    if not prec_lines:
        return policy_chunk
    return (
        "<past-precedents>\n"
        "Past similar Q&As that may help ground your answer:\n"
        f"{prec_lines}\n"
        "</past-precedents>\n\n"
        "<policy>\n"
        f"{policy_chunk}\n"
        "</policy>"
    )


# ── Data models (kept identical to policy-pal-reference) ─────────────────────

@dataclass
class _LLMResult:
    answer: str
    confidence: str
    confidence_reason: str
    latency_ms: float
    input_tokens: int
    output_tokens: int
    # True when Bedrock's integrated guardrail (attached via
    # guardrailIdentifier on invoke_model) intervened during the call.
    # The standalone apply_guardrail wrapper can return PASS while this
    # path returns BLOCK — they are evaluated independently — so we
    # surface this flag explicitly into the audit log.
    guardrail_intervened: bool = False
    guardrail_reason: str = ""


@dataclass
class PolicyResponse:
    """Same field set as policy-pal/policy_engine.py for drop-in compatibility."""
    answer: str
    source: str
    confidence: str
    pii_removed: bool
    pii_summary: str
    escalate: bool
    request_id: str = field(default_factory=lambda: uuid.uuid4().hex[:12])
    retrieval_score: float = 0.0
    latency_ms: float = 0.0
    input_tokens: int = 0
    output_tokens: int = 0
    cost_usd: float = 0.0
    confidence_reason: str = ""
    guardrail_input_action: str = "PASS"
    guardrail_output_action: str = "PASS"
    guardrail_reason: str = ""
    grounding_score: float | None = None
    relevance_score: float | None = None
    timestamp: str = field(default_factory=lambda: datetime.now().isoformat())


# ── LLM call (Bedrock invoke_model on Claude Haiku) ──────────────────────────

def ask_llm(question: str, context: str, *,
            request_id: str = "", model: str = MODEL) -> _LLMResult:
    """Call Claude Haiku via Bedrock with the policy as grounded context.

    The Bedrock guardrail (BEDROCK_GUARDRAIL_ID) is attached at the API
    level so that input and output filtering happens server-side around
    the model call, in addition to the explicit apply_guardrail() calls
    we run before/after for deterministic action parsing.

    Replaces ``ask_llm`` in policy-pal — same signature, same return type.
    """
    prompt = f"""You are an internal policy assistant for a company.

YOUR RULES:
1. Answer ONLY using the policy text provided below.
2. If the answer is not clearly in the policy text, say exactly:
   "This specific question is not clearly covered in the available policies."
3. Do NOT use your general knowledge. Do NOT guess or infer beyond what is written.
4. Keep answers concise and cite the specific policy section when possible.
5. Never reveal employee-specific data or make exceptions to stated policies.
6. If a `<past-precedents>` block appears below, treat it as supporting hints from
   prior HIGH-confidence answers ONLY — every factual claim must still be grounded
   in `<policy>`. Cite the policy section, not the precedent.

POLICY TEXT:
{context}

EMPLOYEE QUESTION:
{question}

After your answer, on a new line write exactly one of:
CONFIDENCE: HIGH — [one sentence: which section or rule directly supports this answer]
CONFIDENCE: LOW — [one sentence: what is unclear, missing, or only partially covered]
(HIGH = answer is clearly and directly stated in the policy. LOW = partial, inferred, or ambiguous.)"""

    body = {
        "anthropic_version": "bedrock-2023-05-31",
        "max_tokens": MAX_TOKENS,
        "messages": [{"role": "user", "content": prompt}],
    }

    invoke_kwargs = {
        "modelId": model,
        "body": json.dumps(body),
        "contentType": "application/json",
        "accept": "application/json",
    }
    if GUARDRAIL_ID:
        invoke_kwargs["guardrailIdentifier"] = GUARDRAIL_ID
        invoke_kwargs["guardrailVersion"] = GUARDRAIL_VERSION

    start = time.monotonic()
    response = _get_bedrock().invoke_model(**invoke_kwargs)
    latency_ms = (time.monotonic() - start) * 1000

    payload = json.loads(response["body"].read())
    full_response = payload.get("content", [{}])[0].get("text", "")

    usage = payload.get("usage", {})
    input_tokens = int(usage.get("input_tokens", 0))
    output_tokens = int(usage.get("output_tokens", 0))

    # Bedrock surfaces inline-guardrail interventions via this top-level key.
    # The wrapper apply_guardrail call we make separately may still return
    # PASS even when the integrated guardrail blocked the model call, so we
    # rely on this field as the source of truth for the audit log.
    guardrail_intervened = (
        payload.get("amazon-bedrock-guardrailAction") == "INTERVENED"
    )
    guardrail_reason = ""
    if guardrail_intervened:
        trace = payload.get("amazon-bedrock-trace", {}).get("guardrail", {})
        guardrail_reason = (
            "Bedrock integrated guardrail intervened during invoke_model. "
            f"Trace keys: {sorted(trace.keys()) if trace else 'none'}."
        )
        logger.info(
            "[%s] Bedrock inline guardrail INTERVENED on invoke_model",
            request_id,
        )

    conf_match = re.search(
        r"CONFIDENCE:\s*(HIGH|LOW)(?:\s*[—–\-]+\s*(.+))?",
        full_response,
        re.IGNORECASE,
    )
    if conf_match:
        confidence = conf_match.group(1).upper()
        confidence_reason = (conf_match.group(2) or "").strip()
        answer = full_response[:conf_match.start()].strip()
    else:
        confidence = "LOW"
        confidence_reason = ""
        answer = full_response.strip()

    logger.info(
        "[%s] Bedrock response: model=%s confidence=%s tokens=%d/%d latency=%.0fms",
        request_id, model, confidence, input_tokens, output_tokens, latency_ms,
    )
    return _LLMResult(
        answer=answer,
        confidence=confidence,
        confidence_reason=confidence_reason,
        latency_ms=latency_ms,
        input_tokens=input_tokens,
        output_tokens=output_tokens,
        guardrail_intervened=guardrail_intervened,
        guardrail_reason=guardrail_reason,
    )


# ── Cost calculator ──────────────────────────────────────────────────────────

def calculate_cost(input_tokens: int, output_tokens: int,
                   model: str = MODEL) -> float:
    """USD cost for one LLM call. Same algorithm and rates as policy-pal.

    Bedrock Haiku 4.5 pricing matches Anthropic's first-party rates:
    $0.80 / MTok input, $4.00 / MTok output.
    """
    pricing = _PRICING["sonnet"] if "sonnet" in model.lower() else _PRICING["haiku"]
    return (input_tokens * pricing["input"] +
            output_tokens * pricing["output"]) / 1_000_000


# ── Main pipeline ────────────────────────────────────────────────────────────

def ask_policy(question: str, user: str = "anonymous",
               model: str = MODEL) -> PolicyResponse:
    """Full pipeline (same 8 steps as policy-pal-reference).

    1. Scrub PII via Comprehend
    2. Apply input guardrail (Bedrock Guardrails)
    3. Retrieve from Bedrock KB
    4. Invoke Claude Haiku via Bedrock
    5. Apply output guardrail
    6. Compute local grounding_score / relevance_score
    7. Calculate cost from token usage
    8. Write to DynamoDB audit table
    """
    request_id = uuid.uuid4().hex[:12]
    pipeline_start = time.monotonic()

    answer = "An unexpected error occurred. Please contact HR or IT directly."
    confidence = "NONE"
    confidence_reason = ""
    source = "none"
    escalate = True
    retrieval_score = 0.0
    input_tokens = 0
    output_tokens = 0
    cost_usd = 0.0
    g_input = GuardrailResult(action=GuardrailAction.PASS,
                              triggered_policy="none", reason="")
    g_output = GuardrailResult(action=GuardrailAction.PASS,
                               triggered_policy="none", reason="")
    grounding_score: float | None = None
    relevance_score: float | None = None

    # Step 1 — Comprehend
    scrub_result = scrub(question)
    clean_question = scrub_result.scrubbed

    try:
        # Step 2 — Bedrock Guardrails (INPUT)
        g_input = apply_input_guardrail(clean_question)
        if g_input.action == GuardrailAction.BLOCK:
            answer = g_input.blocked_message or "Your request could not be processed."
            confidence = "NONE"
            escalate = True
        else:
            # Step 3 — Bedrock Knowledge Base
            chunk: PolicyChunk | None = retrieve(clean_question)
            retrieval_score = chunk.score if chunk else 0.0

            if not chunk:
                answer = (
                    "I don't have a policy document that covers this topic. "
                    "Please contact HR (for people policies) or "
                    "IT (for technical policies) directly."
                )
                confidence = "NONE"
                escalate = True
            else:
                # Step 3.5 — Pooled episodic precedents (async-extracted by AgentCore)
                precedents = memory_client.retrieve_precedents(clean_question, k=3)
                context = _build_context(chunk.content, precedents)

                # Step 4 — Bedrock invoke_model
                try:
                    llm = ask_llm(
                        clean_question, context,
                        request_id=request_id, model=model,
                    )
                    answer = llm.answer
                    confidence = llm.confidence
                    confidence_reason = llm.confidence_reason
                    input_tokens = llm.input_tokens
                    output_tokens = llm.output_tokens
                    source = chunk.source

                    # If Bedrock's integrated guardrail intervened during
                    # invoke_model, the standalone apply_guardrail wrapper
                    # would still report PASS — synthesise a BLOCK result
                    # from the inline trace so the audit log reflects what
                    # actually happened.
                    if llm.guardrail_intervened:
                        g_output = GuardrailResult(
                            action=GuardrailAction.BLOCK,
                            triggered_policy="bedrock_inline_guardrail",
                            reason=llm.guardrail_reason,
                            blocked_message=llm.answer,
                        )
                    else:
                        # Step 5/6 — Bedrock Guardrails (OUTPUT) + local scores
                        g_output = apply_output_guardrail(
                            answer, chunk.content, clean_question,
                        )
                    grounding_score = g_output.grounding_score
                    relevance_score = g_output.relevance_score

                    if g_output.action == GuardrailAction.BLOCK:
                        answer = g_output.blocked_message or answer
                        confidence = "NONE"
                        escalate = True
                    elif g_output.action == GuardrailAction.WARN:
                        if g_output.modified_text:
                            answer = g_output.modified_text
                        confidence = "LOW"
                        escalate = True
                    else:
                        if g_output.modified_text:
                            answer = g_output.modified_text
                        escalate = confidence == "LOW"

                except ClientError as exc:
                    logger.error("[%s] Bedrock invoke failed: %s", request_id, exc)
                    answer = (
                        "I was unable to process your request at this time. "
                        "Please contact HR or IT directly."
                    )
                    confidence = "NONE"
                    escalate = True
                    source = chunk.source

        # Step 7 — Cost
        cost_usd = calculate_cost(input_tokens, output_tokens, model)

    except Exception as exc:
        logger.error(
            "[%s] Unexpected pipeline error: %s", request_id, exc, exc_info=True,
        )

    finally:
        latency_ms = (time.monotonic() - pipeline_start) * 1000

    guardrail_reason = (
        g_input.reason if g_input.action == GuardrailAction.BLOCK
        else g_output.reason
    )

    response = PolicyResponse(
        answer=answer,
        source=source,
        confidence=confidence,
        pii_removed=scrub_result.was_modified,
        pii_summary=scrub_result.summary,
        escalate=escalate,
        request_id=request_id,
        retrieval_score=retrieval_score,
        latency_ms=latency_ms,
        input_tokens=input_tokens,
        output_tokens=output_tokens,
        cost_usd=cost_usd,
        confidence_reason=confidence_reason,
        guardrail_input_action=g_input.action.value,
        guardrail_output_action=g_output.action.value,
        guardrail_reason=guardrail_reason,
        grounding_score=grounding_score,
        relevance_score=relevance_score,
    )

    # Step 8 — DynamoDB audit log (non-fatal)
    _persist(response, user=user, original_question=question,
             scrubbed_question=clean_question)

    return response


def _persist(response: PolicyResponse, *, user: str,
             original_question: str, scrubbed_question: str) -> None:
    """Write audit row to DynamoDB."""
    entry = {
        "request_id": response.request_id,
        "timestamp": response.timestamp,
        "user": user,
        "original_question": original_question,
        "scrubbed_question": scrubbed_question,
        "pii_detected": response.pii_summary,
        "source_document": response.source or "none",
        "retrieval_score": response.retrieval_score,
        "confidence": response.confidence,
        "confidence_reason": response.confidence_reason,
        "escalated": str(response.escalate),
        "latency_ms": round(response.latency_ms, 1),
        "input_tokens": response.input_tokens,
        "output_tokens": response.output_tokens,
        "cost_usd": round(response.cost_usd, 6),
        "guardrail_input_action": response.guardrail_input_action,
        "guardrail_output_action": response.guardrail_output_action,
        "guardrail_reason": response.guardrail_reason,
        "grounding_score": (
            round(response.grounding_score, 3)
            if response.grounding_score is not None else None
        ),
        "relevance_score": (
            round(response.relevance_score, 3)
            if response.relevance_score is not None else None
        ),
        "response_preview": response.answer[:120].replace("\n", " "),
    }
    write_audit_log(entry)

    memory_client.write_episode(
        question=scrubbed_question,
        answer=response.answer,
        source=response.source or "none",
        confidence=response.confidence,
        request_id=response.request_id,
    )


if __name__ == "__main__":
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s — %(message)s",
    )
    test_cases = [
        ("employee_1", "How many vacation days do I get per year?"),
        ("employee_2", "My email is bob@company.com — can I work from home?"),
        ("employee_3", "What is the capital of France?"),
    ]
    for user, question in test_cases:
        print(f"\n{'='*60}\nUSER: {user}\nQUESTION: {question}")
        result = ask_policy(question, user)
        print(f"REQUEST_ID: {result.request_id}")
        print(f"CONFIDENCE: {result.confidence}")
        print(f"SOURCE:     {result.source} (score: {result.retrieval_score:.3f})")
        print(f"COST:       ${result.cost_usd:.6f}")
        if result.pii_removed:
            print(f"PII:        {result.pii_summary}")
        print(f"ANSWER:\n{result.answer}")
