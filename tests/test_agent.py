"""tests/test_agent.py — AgentCore entrypoint shape tests."""

from __future__ import annotations

from unittest.mock import MagicMock, patch

import pytest

from policy_engine import PolicyResponse


@pytest.fixture
def mock_ask_policy():
    with patch("agent.ask_policy") as p:
        p.return_value = PolicyResponse(
            answer="You get 15 vacation days.",
            source="hr_policy.txt",
            confidence="HIGH",
            pii_removed=False,
            pii_summary="No PII detected",
            escalate=False,
            input_tokens=100,
            output_tokens=50,
            cost_usd=0.00028,
            latency_ms=842.3,
        )
        yield p


class TestEntrypoint:
    def test_entrypoint_returns_dict(self, mock_ask_policy) -> None:
        from agent import policy_agent
        result = policy_agent({"question": "How many vacation days?",
                               "user": "employee_1"})
        assert isinstance(result, dict)
        assert result["answer"] == "You get 15 vacation days."
        assert result["confidence"] == "HIGH"

    def test_entrypoint_passes_user(self, mock_ask_policy) -> None:
        from agent import policy_agent
        policy_agent({"question": "Q", "user": "employee_42"})
        args, kwargs = mock_ask_policy.call_args
        assert kwargs.get("user") == "employee_42" or "employee_42" in args

    def test_entrypoint_default_user_is_anonymous(self, mock_ask_policy) -> None:
        from agent import policy_agent
        policy_agent({"question": "Q"})
        args, kwargs = mock_ask_policy.call_args
        assert kwargs.get("user", args[1] if len(args) > 1 else None) == "anonymous"

    def test_entrypoint_serialises_all_fields(self, mock_ask_policy) -> None:
        from agent import policy_agent
        result = policy_agent({"question": "Q"})
        # Every PolicyResponse field must round-trip through asdict() into the dict
        for field in (
            "answer", "source", "confidence", "pii_removed", "pii_summary",
            "escalate", "request_id", "retrieval_score", "latency_ms",
            "input_tokens", "output_tokens", "cost_usd", "confidence_reason",
            "guardrail_input_action", "guardrail_output_action",
            "guardrail_reason", "grounding_score", "relevance_score",
            "timestamp",
        ):
            assert field in result, f"missing field: {field}"
