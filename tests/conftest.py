"""Shared pytest fixtures for policy-pal-aws tests."""

from __future__ import annotations

import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))


@pytest.fixture(autouse=True)
def aws_credentials(monkeypatch):
    """Make sure boto3 never accidentally talks to a real account."""
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "testing")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "testing")
    monkeypatch.setenv("AWS_SESSION_TOKEN", "testing")
    monkeypatch.setenv("AWS_DEFAULT_REGION", "us-east-1")
    monkeypatch.setenv("AWS_REGION", "us-east-1")


@pytest.fixture(autouse=True)
def reset_module_clients(monkeypatch):
    """Force lazy clients in our modules to recreate so each test gets a
    moto-mocked client instead of one cached from a previous test."""
    import audit
    import guardrails
    import memory_client
    import pii_scrubber
    import policy_engine
    import retriever

    audit._dynamodb = None
    guardrails._client = None
    memory_client._client = None
    pii_scrubber._client = None
    policy_engine._bedrock_runtime = None
    retriever._client = None
    yield
