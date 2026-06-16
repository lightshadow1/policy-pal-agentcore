"""tests/test_runtime_integration.py — full-stack HTTP integration test.

Exercises the deployed call shape (POST /invocations on the AgentCore
Runtime entrypoint) against the in-process ASGI app, with all AWS
clients mocked. This is the last gate before `agentcore launch`: if it
passes, anything that still breaks on the deployed runtime is
infrastructure (IAM, region, KMS), not code.

Pattern: httpx.AsyncClient(transport=httpx.ASGITransport(app=...)).
"""

from __future__ import annotations

import json
from unittest.mock import MagicMock, patch

import boto3
import httpx
import pytest
from moto import mock_aws

from guardrails import GuardrailAction, GuardrailResult
from retriever import PolicyChunk


@pytest.fixture
def audit_table():
    with mock_aws():
        client = boto3.client("dynamodb", region_name="us-east-1")
        client.create_table(
            TableName="policy-pal-audit-log",
            KeySchema=[
                {"AttributeName": "request_id", "KeyType": "HASH"},
                {"AttributeName": "timestamp", "KeyType": "RANGE"},
            ],
            AttributeDefinitions=[
                {"AttributeName": "request_id", "AttributeType": "S"},
                {"AttributeName": "timestamp", "AttributeType": "S"},
            ],
            BillingMode="PAY_PER_REQUEST",
        )
        import audit
        audit._dynamodb = None
        yield client


def _bedrock_response(text: str, in_tok: int = 100, out_tok: int = 50) -> dict:
    body = MagicMock()
    body.read.return_value = json.dumps({
        "content": [{"type": "text", "text": text}],
        "usage": {"input_tokens": in_tok, "output_tokens": out_tok},
    }).encode("utf-8")
    return {"body": body}


@pytest.fixture
def patched_pipeline(audit_table):
    """Patch every upstream module the entrypoint touches."""
    with patch("policy_engine.scrub") as p_scrub, \
         patch("policy_engine.apply_input_guardrail") as p_in, \
         patch("policy_engine.retrieve") as p_retrieve, \
         patch("policy_engine._get_bedrock") as p_bedrock, \
         patch("policy_engine.apply_output_guardrail") as p_out, \
         patch("policy_engine.memory_client.retrieve_precedents",
               return_value=[]) as p_mem_r, \
         patch("policy_engine.memory_client.write_episode") as p_mem_w:
        p_scrub.return_value = MagicMock(
            scrubbed="How many vacation days?",
            was_modified=False,
            summary="No PII detected",
        )
        p_in.return_value = GuardrailResult(
            action=GuardrailAction.PASS, triggered_policy="none", reason="",
        )
        p_retrieve.return_value = PolicyChunk(
            source="hr_policy.txt",
            content="employees are entitled to 15 vacation days per year",
            score=0.92,
        )
        p_bedrock.return_value.invoke_model.return_value = _bedrock_response(
            "You are entitled to 15 vacation days per year. "
            "CONFIDENCE: HIGH — Section 1.1.",
        )
        p_out.return_value = GuardrailResult(
            action=GuardrailAction.PASS, triggered_policy="none", reason="",
            grounding_score=0.85, relevance_score=0.7,
        )
        yield {
            "scrub": p_scrub, "input": p_in, "retrieve": p_retrieve,
            "bedrock": p_bedrock, "output": p_out,
            "memory_retrieve": p_mem_r, "memory_write": p_mem_w,
        }


def _asgi_app():
    """Return the underlying ASGI app from agent.app.

    BedrockAgentCoreApp exposes its ASGI handler as the ``app`` instance
    itself, or as ``.app`` / ``.fastapi_app`` depending on SDK version.
    Try in order; fail loudly if none works so the SDK upgrade is
    surfaced immediately.
    """
    from agent import app as bc_app
    for attr in (None, "app", "fastapi_app", "starlette_app", "_app"):
        candidate = bc_app if attr is None else getattr(bc_app, attr, None)
        if candidate is not None and callable(candidate):
            return candidate
    raise RuntimeError(
        "Could not locate the ASGI app on BedrockAgentCoreApp — SDK "
        "internals changed. Inspect with `dir(agent.app)` and update."
    )


@pytest.mark.asyncio
async def test_full_request_returns_all_policy_response_fields(
    patched_pipeline,
):
    """POST /invocations returns 200 with every PolicyResponse field."""
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=_asgi_app()),
        base_url="http://testserver",
    ) as client:
        r = await client.post(
            "/invocations",
            json={"question": "How many vacation days?", "user": "employee_1"},
        )
    assert r.status_code == 200
    body = r.json()
    for field in (
        "answer", "source", "confidence", "pii_removed", "pii_summary",
        "escalate", "request_id", "retrieval_score", "latency_ms",
        "input_tokens", "output_tokens", "cost_usd", "confidence_reason",
        "guardrail_input_action", "guardrail_output_action",
        "guardrail_reason", "grounding_score", "relevance_score",
        "timestamp",
    ):
        assert field in body, f"missing PolicyResponse field: {field}"
    assert body["confidence"] == "HIGH"
    assert body["source"] == "hr_policy.txt"


@pytest.mark.asyncio
async def test_full_request_writes_episode_to_memory(patched_pipeline):
    """End-to-end: a HIGH-confidence call results in memory write_episode."""
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=_asgi_app()),
        base_url="http://testserver",
    ) as client:
        r = await client.post(
            "/invocations",
            json={"question": "How many vacation days?", "user": "u1"},
        )
    assert r.status_code == 200
    patched_pipeline["memory_write"].assert_called_once()
    kwargs = patched_pipeline["memory_write"].call_args.kwargs
    assert kwargs["confidence"] == "HIGH"
    assert kwargs["question"] == "How many vacation days?"


@pytest.mark.asyncio
async def test_precedents_injected_through_full_stack(patched_pipeline):
    """With memory primed, precedents reach the LLM context end-to-end."""
    patched_pipeline["memory_retrieve"].return_value = [
        {"text": "Earlier: vacation days are 15 per year [Source: hr.txt]"}
    ]
    captured_context = {}
    import policy_engine as pe
    original = pe.ask_llm
    def spy(q, ctx, **kw):
        captured_context["ctx"] = ctx
        return original(q, ctx, **kw)
    with patch("policy_engine.ask_llm", side_effect=spy):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=_asgi_app()),
            base_url="http://testserver",
        ) as client:
            r = await client.post(
                "/invocations",
                json={"question": "How many vacation days?", "user": "u2"},
            )
    assert r.status_code == 200
    assert "<past-precedents>" in captured_context["ctx"]
    assert "Earlier: vacation days are 15" in captured_context["ctx"]


@pytest.mark.asyncio
async def test_missing_question_returns_4xx_or_handled(patched_pipeline):
    """Malformed payload should not 500. Either 4xx or a graceful response."""
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=_asgi_app()),
        base_url="http://testserver",
    ) as client:
        r = await client.post("/invocations", json={"user": "u3"})  # no question
    assert r.status_code != 500, (
        f"Entrypoint should not 500 on missing field; got body: {r.text}"
    )


@pytest.mark.asyncio
async def test_ping_endpoint_returns_200(patched_pipeline):
    """AgentCore Runtime requires a /ping health check."""
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=_asgi_app()),
        base_url="http://testserver",
    ) as client:
        r = await client.get("/ping")
    assert r.status_code == 200
