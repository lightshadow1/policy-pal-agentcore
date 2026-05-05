"""retriever.py — Bedrock Knowledge Bases implementation.

Replaces the keyword-based ``find_relevant_policy`` from the policy-pal
reference repo with semantic retrieval against a Bedrock KB backed by S3
Vectors. Returns a ``PolicyChunk`` with the same field names so the rest
of the pipeline doesn't change.
"""

from __future__ import annotations

import logging
import os
import time
from dataclasses import dataclass

import boto3
from botocore.exceptions import ClientError

logger = logging.getLogger(__name__)

AWS_REGION = os.getenv("AWS_REGION", "us-east-1")
KB_ID = os.getenv("BEDROCK_KB_ID", "")
TOP_K = int(os.getenv("BEDROCK_RETRIEVAL_TOP_K", "3"))

_MAX_RETRIES = 3
_BASE_DELAY = 0.5

_client = None


def _get_client():
    global _client
    if _client is None:
        _client = boto3.client("bedrock-agent-runtime", region_name=AWS_REGION)
    return _client


@dataclass
class PolicyChunk:
    """Same field names as the local PolicyChunk so callers don't change."""
    source: str
    content: str
    score: float = 0.0


def retrieve(question: str, kb_id: str | None = None,
             top_k: int = TOP_K) -> PolicyChunk | None:
    """Semantic retrieval against a Bedrock Knowledge Base.

    Returns the highest-scoring chunk or ``None`` if the KB returned no
    results. Retries up to 3 times with exponential backoff on
    ``ThrottlingException``.

    Replaces ``find_relevant_policy(question, docs)`` from policy-pal.
    """
    knowledge_base_id = kb_id or KB_ID
    if not knowledge_base_id:
        logger.warning("retrieve(): BEDROCK_KB_ID not set; returning None")
        return None

    last_error: Exception | None = None
    for attempt in range(_MAX_RETRIES):
        try:
            response = _get_client().retrieve(
                knowledgeBaseId=knowledge_base_id,
                retrievalQuery={"text": question},
                retrievalConfiguration={
                    "vectorSearchConfiguration": {"numberOfResults": top_k}
                },
            )
            break
        except ClientError as exc:
            code = exc.response.get("Error", {}).get("Code", "")
            if code == "ThrottlingException" and attempt < _MAX_RETRIES - 1:
                wait = _BASE_DELAY * (2 ** attempt)
                logger.warning(
                    "Bedrock retrieve throttled (attempt %d) — waiting %.1fs",
                    attempt + 1, wait,
                )
                time.sleep(wait)
                last_error = exc
                continue
            logger.error("Bedrock retrieve failed: %s", exc)
            return None
    else:
        logger.error("Bedrock retrieve exhausted retries: %s", last_error)
        return None

    results = response.get("retrievalResults", [])
    if not results:
        return None

    top = results[0]
    location = top.get("location", {}).get("s3Location", {})
    uri = location.get("uri", "unknown")
    source = uri.rsplit("/", 1)[-1] if uri else "unknown"
    content = top.get("content", {}).get("text", "")
    score = float(top.get("score", 0.0))

    return PolicyChunk(source=source, content=content, score=score)


def sync_data_source(kb_id: str | None = None,
                     data_source_id: str | None = None) -> str:
    """Trigger a Bedrock data-source ingestion job. Returns the job ID.

    Used by the Streamlit "Sync KB" button to refresh the index after
    new policy files are uploaded to S3.
    """
    kb = kb_id or KB_ID
    ds = data_source_id or os.getenv("BEDROCK_DATA_SOURCE_ID", "")
    if not kb or not ds:
        raise RuntimeError("BEDROCK_KB_ID and BEDROCK_DATA_SOURCE_ID must be set.")
    client = boto3.client("bedrock-agent", region_name=AWS_REGION)
    response = client.start_ingestion_job(knowledgeBaseId=kb, dataSourceId=ds)
    return response["ingestionJob"]["ingestionJobId"]


if __name__ == "__main__":
    chunk = retrieve("How many vacation days do I get?")
    print(chunk)
