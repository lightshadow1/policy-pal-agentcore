"""tests/test_agent.py — AgentCore entrypoint shape tests."""

from __future__ import annotations

from unittest.mock import MagicMock, patch

import pytest

from agent import policy_agent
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
        result = policy_agent({"question": "How many vacation days?",
                               "user": "employee_1"})
        assert isinstance(result, dict)
        assert result["answer"] == "You get 15 vacation days."
        assert result["confidence"] == "HIGH"

    def test_entrypoint_passes_user(self, mock_ask_policy) -> None:
        policy_agent({"question": "Q", "user": "employee_42"})
        assert mock_ask_policy.call_args.kwargs["user"] == "employee_42"

    def test_entrypoint_default_user_is_anonymous(self, mock_ask_policy) -> None:
        policy_agent({"question": "Q"})
        assert mock_ask_policy.call_args.kwargs["user"] == "anonymous"

    def test_entrypoint_serialises_all_fields(self, mock_ask_policy) -> None:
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


class TestSpanAttributes:
    def test_span_attributes_set(self, mock_ask_policy) -> None:
        fake_span = MagicMock()
        with patch("agent.trace.get_current_span", return_value=fake_span):
            policy_agent({"question": "Q", "user": "u1"})

        # Four custom attributes must be set
        attr_names = [c.args[0] for c in fake_span.set_attribute.call_args_list]
        assert "policy.latency_ms" in attr_names
        assert "policy.cost_usd" in attr_names
        assert "policy.confidence" in attr_names
        assert "policy.escalated" in attr_names

    def test_span_attribute_values(self, mock_ask_policy) -> None:
        fake_span = MagicMock()
        with patch("agent.trace.get_current_span", return_value=fake_span):
            policy_agent({"question": "Q"})

        calls = {c.args[0]: c.args[1] for c in fake_span.set_attribute.call_args_list}
        assert calls["policy.confidence"] == "HIGH"
        assert calls["policy.escalated"] is False
        assert calls["policy.latency_ms"] == pytest.approx(842.3)
        assert calls["policy.cost_usd"] == pytest.approx(0.00028)
