"""tests/test_retriever.py — Bedrock KB retrieval with mocked client."""

from __future__ import annotations

from unittest.mock import patch

import pytest
from botocore.exceptions import ClientError

from retriever import PolicyChunk, retrieve


def _make_kb_response(chunks: list[dict]) -> dict:
    return {"retrievalResults": chunks}


def _chunk(uri: str, text: str, score: float) -> dict:
    return {
        "location": {"type": "S3", "s3Location": {"uri": uri}},
        "content": {"text": text},
        "score": score,
    }


def _throttle_error() -> ClientError:
    return ClientError(
        error_response={"Error": {"Code": "ThrottlingException",
                                  "Message": "rate"}},
        operation_name="Retrieve",
    )


class TestRetrieve:
    def test_returns_top_chunk(self) -> None:
        with patch("retriever._get_client") as mock_client:
            mock_client.return_value.retrieve.return_value = _make_kb_response([
                _chunk("s3://b/hr_policy.txt", "vacation days policy", 0.91),
                _chunk("s3://b/it_policy.txt", "device policy", 0.42),
            ])
            chunk = retrieve("vacation days?", kb_id="kb-123")
        assert isinstance(chunk, PolicyChunk)
        assert chunk.source == "hr_policy.txt"
        assert chunk.score == pytest.approx(0.91)
        assert "vacation" in chunk.content

    def test_no_results_returns_none(self) -> None:
        with patch("retriever._get_client") as mock_client:
            mock_client.return_value.retrieve.return_value = _make_kb_response([])
            assert retrieve("zzz", kb_id="kb-123") is None

    def test_missing_kb_id_returns_none(self) -> None:
        # No env, no override
        with patch("retriever.KB_ID", ""):
            assert retrieve("anything") is None

    def test_kb_retry_on_throttling(self) -> None:
        """Throttling gets retried and eventually succeeds."""
        # Two throttles, then success
        side_effects = [
            _throttle_error(),
            _throttle_error(),
            _make_kb_response([_chunk("s3://b/hr.txt", "ok", 0.5)]),
        ]
        with patch("retriever._get_client") as mock_client, \
             patch("retriever.time.sleep"):  # don't actually sleep in tests
            mock_client.return_value.retrieve.side_effect = side_effects
            chunk = retrieve("q", kb_id="kb-1")
        assert chunk is not None
        assert chunk.source == "hr.txt"

    def test_throttling_eventually_gives_up(self) -> None:
        side_effects = [_throttle_error()] * 5
        with patch("retriever._get_client") as mock_client, \
             patch("retriever.time.sleep"):
            mock_client.return_value.retrieve.side_effect = side_effects
            chunk = retrieve("q", kb_id="kb-1")
        assert chunk is None

    def test_non_throttling_error_returns_none_immediately(self) -> None:
        err = ClientError(
            error_response={"Error": {"Code": "AccessDeniedException",
                                      "Message": "no"}},
            operation_name="Retrieve",
        )
        with patch("retriever._get_client") as mock_client:
            mock_client.return_value.retrieve.side_effect = err
            assert retrieve("q", kb_id="kb-1") is None
