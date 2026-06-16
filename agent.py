"""agent.py — Bedrock AgentCore Runtime entrypoint.

Wraps the existing 8-step pipeline (policy_engine.ask_policy) as a
deployable agent surface. The function body is intentionally thin: all
the business logic stays in policy_engine so stress_test.py and
compare_models.py can keep importing ask_policy directly.

Local dev:  `agentcore launch -local`  → HTTP at localhost:8080
Deploy:     `agentcore launch`         → returns an agent ARN
"""

from __future__ import annotations

import dataclasses
import logging

from bedrock_agentcore import BedrockAgentCoreApp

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
    return dataclasses.asdict(response)


if __name__ == "__main__":
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s — %(message)s",
    )
    app.run()
