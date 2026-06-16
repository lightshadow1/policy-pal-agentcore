"""memory_client.py — AgentCore Memory wrapper for pooled episodic precedents.

Two operations on the AgentCore Memory data plane (``bedrock-agentcore``):

* ``write_episode(question, answer, source, confidence, request_id)``
    Calls ``create_event`` with a USER + ASSISTANT conversational pair so
    AgentCore's configured *episodic memory strategy* (set up in Task 9)
    extracts a structured episode asynchronously. Only HIGH-confidence
    answers are written — LOW/NONE answers are escalations, not precedent
    material.

* ``retrieve_precedents(question, k=3)``
    Calls ``retrieve_memory_records`` with the namespace configured at
    the memory resource (``AGENTCORE_MEMORY_NAMESPACE``). Returns the
    extracted episodes as raw text records; the prompt template in
    ``policy_engine`` wraps them as in-context examples between KB chunk
    (step 3) and LLM (step 4).

Pooling
-------
All events go to a single ``actorId`` + ``sessionId`` so the precedent
store is global across users. PII has already been scrubbed upstream by
Comprehend before we ever get here — never store the raw input.

Failure contract
----------------
Both functions are non-fatal. A memory outage must NOT block the user's
query (same contract as ``audit.py``). Errors are logged and swallowed;
the caller sees ``[]`` (retrieve) or ``None`` (write).
"""

from __future__ import annotations

import datetime as _dt
import logging
import os

import boto3
from botocore.exceptions import BotoCoreError, ClientError

logger = logging.getLogger(__name__)

AWS_REGION = os.getenv("AWS_REGION", "us-east-1")
DEFAULT_NAMESPACE = "/policy-pal/global/episodes/"
ACTOR_ID = "policy-pal-pooled"
SESSION_ID = "policy-pal-precedents-pool"

_client = None


def _get_client():
    global _client
    if _client is None:
        _client = boto3.client("bedrock-agentcore", region_name=AWS_REGION)
    return _client


def _memory_id() -> str:
    return os.getenv("AGENTCORE_MEMORY_ID", "")


def _namespace() -> str:
    return os.getenv("AGENTCORE_MEMORY_NAMESPACE", DEFAULT_NAMESPACE)


def retrieve_precedents(question: str, k: int = 3) -> list[dict]:
    """Return up to ``k`` extracted-episode records most similar to ``question``.

    Each returned dict has a single key ``text`` — the AgentCore-extracted
    episode narrative. ``policy_engine._build_context`` wraps these as
    in-context learning examples. Returns ``[]`` if memory is unconfigured
    or any boto error occurs — retrieval must never break the pipeline.

    The episodic strategy must be configured at the memory resource
    (Task 9); extraction is async, so early calls return ``[]`` until the
    warm-up queries land.
    """
    mid = _memory_id()
    if not mid:
        logger.debug("retrieve_precedents: AGENTCORE_MEMORY_ID unset; skipping")
        return []
    try:
        response = _get_client().retrieve_memory_records(
            memoryId=mid,
            namespace=_namespace(),
            searchCriteria={"searchQuery": question, "topK": k},
        )
    except (BotoCoreError, ClientError) as exc:
        logger.warning("Memory retrieve failed (returning []): %s", exc)
        return []

    episodes: list[dict] = []
    # boto3's bedrock-agentcore returns "memoryRecordSummaries" (not the
    # "memoryRecords" shown in some AgentCore preview docs). Each summary
    # wraps a {"content": {"text": ...}} extracted-episode narrative.
    for record in response.get("memoryRecordSummaries", []):
        text = record.get("content", {}).get("text", "")
        if text:
            episodes.append({"text": text})
    return episodes


def write_episode(*, question: str, answer: str, source: str,
                  confidence: str, request_id: str) -> None:
    """Persist one Q&A turn as conversational events for episodic extraction.

    Skips silently when:
    - ``confidence != "HIGH"`` (LOW/NONE are escalations, not precedents)
    - ``AGENTCORE_MEMORY_ID`` is unset (local-only dev path)
    - any boto error occurs (non-fatal — same contract as ``audit.py``)
    """
    if confidence != "HIGH":
        return
    mid = _memory_id()
    if not mid:
        logger.debug("write_episode: AGENTCORE_MEMORY_ID unset; skipping")
        return

    # Embed the citation in the ASSISTANT text so the extracted episode
    # carries source provenance — useful when surfaced as ICL.
    assistant_text = f"{answer}\n\n[Source: {source}]"

    try:
        _get_client().create_event(
            memoryId=mid,
            actorId=ACTOR_ID,
            sessionId=SESSION_ID,
            eventTimestamp=_dt.datetime.now(tz=_dt.timezone.utc),
            payload=[
                {"conversational": {"role": "USER",
                                    "content": {"text": question}}},
                {"conversational": {"role": "ASSISTANT",
                                    "content": {"text": assistant_text}}},
            ],
        )
    except (BotoCoreError, ClientError) as exc:
        logger.warning("Memory write failed (non-fatal) for %s: %s",
                       request_id, exc)
