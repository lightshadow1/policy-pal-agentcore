"""policy_client.py — Streamlit's bridge to the policy agent.

Two call modes, switched by the AGENTCORE_AGENT_ARN env var:

* Unset (local dev): `ask()` calls policy_engine.ask_policy() directly
  in-process. Identical behaviour to the pre-AgentCore app.
* Set (deployed):    `ask()` invokes the AgentCore Runtime over HTTP
  via boto3 `bedrock-agentcore.invoke_agent_runtime`.

Both modes return a dict with the same shape as PolicyResponse so the
Streamlit UI doesn't need to know which path it took.
"""

from __future__ import annotations

import dataclasses
import json
import logging
import os

import boto3

from policy_engine import ask_policy

logger = logging.getLogger(__name__)

AWS_REGION = os.getenv("AWS_REGION", "us-east-1")

_agentcore_client = None


def _get_agentcore_client():
    global _agentcore_client
    if _agentcore_client is None:
        _agentcore_client = boto3.client("bedrock-agentcore", region_name=AWS_REGION)
    return _agentcore_client


def ask(question: str, user: str = "anonymous") -> dict:
    """Return a PolicyResponse-shaped dict.

    Routes to the local ask_policy() function or the deployed AgentCore
    runtime based on AGENTCORE_AGENT_ARN. The caller can't tell which
    path was taken — both return the same 17-field dict.
    """
    agent_arn = os.getenv("AGENTCORE_AGENT_ARN", "").strip()

    if not agent_arn:
        logger.debug("policy_client: local mode (AGENTCORE_AGENT_ARN unset)")
        response = ask_policy(question, user=user)
        return dataclasses.asdict(response)

    logger.debug("policy_client: deployed mode → %s", agent_arn)
    payload = json.dumps({"question": question, "user": user})
    result = _get_agentcore_client().invoke_agent_runtime(
        agentRuntimeArn=agent_arn,
        payload=payload,
    )
    body = result["response"].read()
    return json.loads(body)
