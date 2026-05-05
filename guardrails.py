"""guardrails.py — Bedrock Guardrails wrapper.

Replaces the local guardrails.py from the policy-pal reference repo. The
two public entry points are ``apply_input_guardrail`` and
``apply_output_guardrail``; both call ``bedrock-runtime.apply_guardrail()``
and translate the response into the local ``GuardrailAction`` enum so the
pipeline can keep its existing branching logic.

Why we still compute grounding/relevance locally
------------------------------------------------
Bedrock Guardrails *enforces* a contextual-grounding threshold internally
but does **not** return the underlying score back to the caller — only a
``intervened/none`` action. Observability is one of the gaps from the
"five enterprise patterns" Post 2 essay, so we recompute grounding and
relevance locally (same algorithm as the policy-pal reference repo) and
attach them to every PolicyResponse for audit and dashboarding.
"""

from __future__ import annotations

import logging
import os
from dataclasses import dataclass
from enum import Enum

import boto3
from botocore.exceptions import ClientError

from pii_scrubber import scrub

logger = logging.getLogger(__name__)

AWS_REGION = os.getenv("AWS_REGION", "us-east-1")
GUARDRAIL_ID = os.getenv("BEDROCK_GUARDRAIL_ID", "")
GUARDRAIL_VERSION = os.getenv("BEDROCK_GUARDRAIL_VERSION", "DRAFT")

# Stop words for local grounding/relevance scoring (same set as policy-pal)
STOP_WORDS: frozenset[str] = frozenset({
    "the", "a", "an", "is", "are", "i", "my", "can", "do", "for",
    "what", "how", "when", "where", "who", "will", "be", "in", "of",
    "to", "and", "or", "but", "it", "this", "that", "with", "at",
    "by", "from", "on", "as", "if", "not", "was", "has", "have",
    "had", "its", "your", "our", "their", "we", "they", "you",
})


_client = None


def _get_client():
    global _client
    if _client is None:
        _client = boto3.client("bedrock-runtime", region_name=AWS_REGION)
    return _client


# ── Action enum ──────────────────────────────────────────────────────────────

class GuardrailAction(str, Enum):
    """Mirrors the local guardrails.py enum for drop-in replacement."""
    PASS = "PASS"
    WARN = "WARN"
    BLOCK = "BLOCK"


@dataclass
class GuardrailResult:
    action: GuardrailAction
    triggered_policy: str
    reason: str
    grounding_score: float | None = None
    relevance_score: float | None = None
    modified_text: str | None = None
    blocked_message: str | None = None


_BLOCKED_INPUT_MESSAGE = (
    "Your question could not be processed. "
    "Please ask a question related to company HR or IT policies."
)


# ── apply_guardrail wrapper ──────────────────────────────────────────────────

def _apply_guardrail(text: str, source: str, *,
                     guardrail_id: str | None = None,
                     guardrail_version: str | None = None) -> dict:
    """Low-level call to bedrock-runtime.apply_guardrail()."""
    gid = guardrail_id or GUARDRAIL_ID
    gver = guardrail_version or GUARDRAIL_VERSION
    if not gid:
        raise RuntimeError("BEDROCK_GUARDRAIL_ID not set.")
    return _get_client().apply_guardrail(
        guardrailIdentifier=gid,
        guardrailVersion=gver,
        source=source,  # "INPUT" or "OUTPUT"
        content=[{"text": {"text": text}}],
    )


def _parse_action(response: dict) -> tuple[GuardrailAction, str, str]:
    """Translate Bedrock's response into (action, triggered_policy, reason)."""
    action_str = response.get("action", "NONE")
    if action_str == "GUARDRAIL_INTERVENED":
        # Try to identify which assessment intervened — Bedrock returns a
        # list of assessments, each carrying a topic / sensitive-info /
        # content / word entry that triggered.
        assessments = response.get("assessments") or []
        triggered = "guardrail_intervened"
        reason_parts: list[str] = []
        for a in assessments:
            for key in (
                "topicPolicy",
                "contentPolicy",
                "wordPolicy",
                "sensitiveInformationPolicy",
                "contextualGroundingPolicy",
            ):
                section = a.get(key)
                if section:
                    triggered = key
                    reason_parts.append(key)
                    break
        reason = "; ".join(reason_parts) or "Guardrail intervened."
        return GuardrailAction.BLOCK, triggered, reason
    return GuardrailAction.PASS, "none", "All guardrail checks passed."


# ── Local scoring helpers (identical algorithm to policy-pal reference) ──────

def _score_grounding(answer: str, source_doc: str) -> float:
    """Bedrock Guardrails hides this — we compute it ourselves because
    observability is one of the gaps from Post 2."""
    answer_words = {
        w for w in answer.lower().split()
        if len(w) >= 4 and w not in STOP_WORDS
    }
    if not answer_words:
        return 1.0
    source_words = {w for w in source_doc.lower().split() if len(w) >= 4}
    return len(answer_words & source_words) / len(answer_words)


def _score_relevance(answer: str, question: str) -> float:
    """Bedrock Guardrails hides this — we compute it ourselves because
    observability is one of the gaps from Post 2."""
    question_words = {
        w for w in question.lower().split()
        if len(w) >= 4 and w not in STOP_WORDS
    }
    if not question_words:
        return 1.0
    answer_words = {w for w in answer.lower().split() if len(w) >= 4}
    return len(question_words & answer_words) / len(question_words)


# ── Public entry points ──────────────────────────────────────────────────────

def apply_input_guardrail(question: str) -> GuardrailResult:
    """Pre-LLM input check. Replaces ``check_input`` from policy-pal."""
    try:
        response = _apply_guardrail(question, "INPUT")
    except (ClientError, RuntimeError) as exc:
        logger.warning("apply_input_guardrail failed open: %s", exc)
        return GuardrailResult(
            action=GuardrailAction.PASS,
            triggered_policy="error",
            reason=f"Guardrail call failed; passing through: {exc}",
        )

    action, policy, reason = _parse_action(response)
    if action == GuardrailAction.BLOCK:
        outputs = response.get("outputs") or []
        modified = outputs[0]["text"] if outputs else None
        return GuardrailResult(
            action=action,
            triggered_policy=policy,
            reason=reason,
            blocked_message=modified or _BLOCKED_INPUT_MESSAGE,
            modified_text=modified,
        )
    return GuardrailResult(action=action, triggered_policy=policy, reason=reason)


def apply_output_guardrail(answer: str, source_doc: str,
                           question: str) -> GuardrailResult:
    """Post-LLM output check. Replaces ``check_output`` from policy-pal.

    Combines two signals:
      1. Bedrock Guardrails ``apply_guardrail(source="OUTPUT")``.
      2. Locally computed grounding + relevance (Bedrock hides these).
    """
    grounding = _score_grounding(answer, source_doc)
    relevance = _score_relevance(answer, question)

    # Output PII masking — Bedrock will mask in its own response, but we
    # also re-run our scrubber for parity with the local pipeline so the
    # caller can rely on a single ``modified_text`` field.
    pii_result = scrub(answer)
    modified_text = pii_result.scrubbed if pii_result.was_modified else None

    try:
        response = _apply_guardrail(answer, "OUTPUT")
    except (ClientError, RuntimeError) as exc:
        logger.warning("apply_output_guardrail failed open: %s", exc)
        return GuardrailResult(
            action=GuardrailAction.PASS,
            triggered_policy="error",
            reason=f"Guardrail call failed; passing through: {exc}",
            grounding_score=grounding,
            relevance_score=relevance,
            modified_text=modified_text,
        )

    action, policy, reason = _parse_action(response)

    # Bedrock returns its sanitised text in `outputs[0].text` when it
    # intervenes — prefer that to our local scrubber output if present.
    outputs = response.get("outputs") or []
    if outputs and outputs[0].get("text"):
        modified_text = outputs[0]["text"]

    if action == GuardrailAction.BLOCK:
        return GuardrailResult(
            action=action,
            triggered_policy=policy,
            reason=reason,
            grounding_score=grounding,
            relevance_score=relevance,
            modified_text=modified_text,
            blocked_message=modified_text or _BLOCKED_INPUT_MESSAGE,
        )

    return GuardrailResult(
        action=action,
        triggered_policy=policy if pii_result.was_modified is False
        else "output_pii_masked",
        reason=(
            f"Output PII masked: {pii_result.summary}"
            if pii_result.was_modified else reason
        ),
        grounding_score=grounding,
        relevance_score=relevance,
        modified_text=modified_text,
    )
