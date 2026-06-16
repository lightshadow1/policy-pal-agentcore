"""agent.py — Bedrock AgentCore Runtime entrypoint.

Wraps the existing 8-step pipeline (policy_engine.ask_policy) as a
deployable agent surface. The function body is intentionally thin: all
the business logic stays in policy_engine so stress_test.py and
compare_models.py can keep importing ask_policy directly.

Span attributes (policy.*) are set on the current OTel span — when
running inside AgentCore Runtime these flow to the AgentCore dashboard.
When running outside (e.g. unit tests), the no-op tracer absorbs them.

Local dev:  `agentcore launch --local`  → HTTP at localhost:8080
Deploy:     `agentcore launch`         → returns an agent ARN
"""

from __future__ import annotations

import dataclasses
import logging

from bedrock_agentcore import BedrockAgentCoreApp
from opentelemetry import trace

from policy_engine import ask_policy

logger = logging.getLogger(__name__)

app = BedrockAgentCoreApp()


@app.entrypoint
def policy_agent(payload: dict) -> dict:
    """Single entrypoint for the policy assistant agent.

    Payload shape:
        {"question": str, "user": str (optional, default "anonymous")}

    Returns the full PolicyResponse as a plain dict so the runtime can
    serialise it over HTTP without dataclass awareness.
    """
    question = payload.get("question", "")
    user = payload.get("user", "anonymous")
    response = ask_policy(question, user=user)

    # Attach the four metrics that emit_metric used to publish to
    # CloudWatch — AgentCore Observability picks these up as span attributes.
    span = trace.get_current_span()
    span.set_attribute("policy.latency_ms", response.latency_ms)
    span.set_attribute("policy.cost_usd", response.cost_usd)
    span.set_attribute("policy.confidence", response.confidence)
    span.set_attribute("policy.escalated", response.escalate)

    return dataclasses.asdict(response)


if __name__ == "__main__":
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s — %(message)s",
    )
    app.run()
