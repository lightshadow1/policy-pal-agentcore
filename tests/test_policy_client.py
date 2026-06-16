"""tests/test_policy_client.py — local vs deployed call-mode switch."""

from __future__ import annotations

import json
from unittest.mock import MagicMock, patch

import pytest

from policy_engine import PolicyResponse


@pytest.fixture(autouse=True)
def reset_client_module(monkeypatch):
    import policy_client
    policy_client._agentcore_client = None
    yield


class TestLocalMode:
    """When AGENTCORE_AGENT_ARN is unset, calls go through ask_policy."""

    def test_local_mode_calls_ask_policy(self, monkeypatch) -> None:
        monkeypatch.delenv("AGENTCORE_AGENT_ARN", raising=False)
        fake_response = PolicyResponse(
            answer="A", source="hr.txt", confidence="HIGH",
            pii_removed=False, pii_summary="No PII detected", escalate=False,
        )
        with patch("policy_client.ask_policy", return_value=fake_response) as p:
            from policy_client import ask
            result = ask("Q", "u1")
            p.assert_called_once_with("Q", user="u1")
            assert result["answer"] == "A"
            assert result["confidence"] == "HIGH"


class TestDeployedMode:
    """When AGENTCORE_AGENT_ARN is set, calls go through boto3."""

    def test_deployed_mode_invokes_agent_runtime(self, monkeypatch) -> None:
        monkeypatch.setenv(
            "AGENTCORE_AGENT_ARN",
            "arn:aws:bedrock-agentcore:us-east-1:123456789012:runtime/policy-pal",
        )
        # The runtime's response is a dict; boto3 returns it under "response"
        body_bytes = json.dumps({
            "answer": "Remote A", "source": "hr.txt", "confidence": "HIGH",
            "pii_removed": False, "pii_summary": "No PII detected",
            "escalate": False, "request_id": "abc123",
            "retrieval_score": 0.9, "latency_ms": 500.0,
            "input_tokens": 100, "output_tokens": 50, "cost_usd": 0.0003,
            "confidence_reason": "", "guardrail_input_action": "PASS",
            "guardrail_output_action": "PASS", "guardrail_reason": "",
            "grounding_score": 0.8, "relevance_score": 0.7,
            "timestamp": "2026-06-07T10:00:00",
        }).encode("utf-8")
        body_stream = MagicMock()
        body_stream.read.return_value = body_bytes

        mock_client = MagicMock()
        mock_client.invoke_agent_runtime.return_value = {"response": body_stream}

        with patch("policy_client.boto3.client", return_value=mock_client):
            from policy_client import ask
            result = ask("Q", "u1")
            mock_client.invoke_agent_runtime.assert_called_once()
            call_kwargs = mock_client.invoke_agent_runtime.call_args.kwargs
            assert call_kwargs["agentRuntimeArn"].endswith("policy-pal")
            payload = json.loads(call_kwargs["payload"])
            assert payload == {"question": "Q", "user": "u1"}
            assert result["answer"] == "Remote A"
