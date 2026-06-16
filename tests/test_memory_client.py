"""tests/test_memory_client.py — AgentCore Memory wrapper unit tests."""

from __future__ import annotations

from unittest.mock import MagicMock, patch

import pytest
from botocore.exceptions import ClientError

import memory_client


@pytest.fixture(autouse=True)
def env(monkeypatch):
    monkeypatch.setenv("AGENTCORE_MEMORY_ID", "mem-test")
    monkeypatch.setenv("AGENTCORE_MEMORY_NAMESPACE", "/policy-pal/global/episodes/")
    monkeypatch.setenv("AWS_REGION", "us-east-1")
    memory_client._client = None
    yield
    memory_client._client = None


class TestRetrievePrecedents:
    def test_returns_empty_when_memory_id_unset(self, monkeypatch) -> None:
        monkeypatch.delenv("AGENTCORE_MEMORY_ID")
        memory_client._client = None
        assert memory_client.retrieve_precedents("Q") == []

    def test_calls_retrieve_memory_records_with_namespace(self) -> None:
        mock = MagicMock()
        mock.retrieve_memory_records.return_value = {
            "memoryRecordSummaries": [
                {"content": {"text": "Episode A: vacation Q&A narrative ..."}},
                {"content": {"text": "Episode B: vacation Q&A narrative ..."}},
            ]
        }
        with patch("memory_client.boto3.client", return_value=mock):
            results = memory_client.retrieve_precedents("vacation days?", k=3)
            assert len(results) == 2
            assert results[0]["text"].startswith("Episode A")
            mock.retrieve_memory_records.assert_called_once()
            kwargs = mock.retrieve_memory_records.call_args.kwargs
            assert kwargs["memoryId"] == "mem-test"
            assert kwargs["namespace"] == "/policy-pal/global/episodes/"
            assert kwargs["searchCriteria"]["searchQuery"] == "vacation days?"
            assert kwargs["searchCriteria"]["topK"] == 3

    def test_returns_record_text_verbatim(self) -> None:
        mock = MagicMock()
        mock.retrieve_memory_records.return_value = {
            "memoryRecordSummaries": [
                {"content": {"text": "The user asked how many vacation days "
                                       "and was told 15. Source: hr_policy.txt"}},
            ]
        }
        with patch("memory_client.boto3.client", return_value=mock):
            results = memory_client.retrieve_precedents("Q", k=1)
            assert results == [{"text": "The user asked how many vacation days "
                                          "and was told 15. Source: hr_policy.txt"}]

    def test_skips_records_with_empty_text(self) -> None:
        mock = MagicMock()
        mock.retrieve_memory_records.return_value = {
            "memoryRecordSummaries": [
                {"content": {"text": ""}},
                {"content": {"text": "real episode"}},
                {"content": {}},
            ]
        }
        with patch("memory_client.boto3.client", return_value=mock):
            results = memory_client.retrieve_precedents("Q")
            assert results == [{"text": "real episode"}]

    def test_swallows_client_errors(self) -> None:
        mock = MagicMock()
        mock.retrieve_memory_records.side_effect = ClientError(
            {"Error": {"Code": "ThrottlingException"}}, "RetrieveMemoryRecords",
        )
        with patch("memory_client.boto3.client", return_value=mock):
            assert memory_client.retrieve_precedents("Q") == []


class TestWriteEpisode:
    def test_calls_create_event_with_user_assistant_pair(self) -> None:
        mock = MagicMock()
        with patch("memory_client.boto3.client", return_value=mock):
            memory_client.write_episode(
                question="How many vacation days?",
                answer="You are entitled to 15 vacation days per year.",
                source="hr_policy.txt",
                confidence="HIGH",
                request_id="abc123",
            )
            mock.create_event.assert_called_once()
            kwargs = mock.create_event.call_args.kwargs
            assert kwargs["memoryId"] == "mem-test"
            assert kwargs["actorId"] == "policy-pal-pooled"
            assert kwargs["sessionId"] == "policy-pal-precedents-pool"
            # boto3 requires datetime, not int — see https://docs.aws.amazon.com/bedrock-agentcore/
            import datetime as _dt
            assert isinstance(kwargs["eventTimestamp"], _dt.datetime)
            assert kwargs["eventTimestamp"].tzinfo is not None

            payload = kwargs["payload"]
            assert len(payload) == 2, "expected USER + ASSISTANT pair"
            user_msg, assistant_msg = payload
            assert user_msg["conversational"]["role"] == "USER"
            assert user_msg["conversational"]["content"]["text"] == "How many vacation days?"
            assert assistant_msg["conversational"]["role"] == "ASSISTANT"
            assistant_text = assistant_msg["conversational"]["content"]["text"]
            assert "15 vacation days" in assistant_text
            assert "hr_policy.txt" in assistant_text, "citation should be embedded"

    def test_skips_when_confidence_not_high(self) -> None:
        mock = MagicMock()
        with patch("memory_client.boto3.client", return_value=mock):
            for conf in ("LOW", "NONE", ""):
                memory_client.write_episode(
                    question="Q", answer="A", source="x",
                    confidence=conf, request_id="r",
                )
            mock.create_event.assert_not_called()

    def test_skips_when_memory_id_unset(self, monkeypatch) -> None:
        monkeypatch.delenv("AGENTCORE_MEMORY_ID")
        memory_client._client = None
        mock = MagicMock()
        with patch("memory_client.boto3.client", return_value=mock):
            memory_client.write_episode(
                question="Q", answer="A", source="x",
                confidence="HIGH", request_id="r",
            )
            mock.create_event.assert_not_called()

    def test_swallows_client_errors(self) -> None:
        mock = MagicMock()
        mock.create_event.side_effect = ClientError(
            {"Error": {"Code": "InternalServerException"}}, "CreateEvent",
        )
        with patch("memory_client.boto3.client", return_value=mock):
            # Must not raise — memory writes are non-fatal like the audit log.
            memory_client.write_episode(
                question="Q", answer="A", source="x",
                confidence="HIGH", request_id="r",
            )
