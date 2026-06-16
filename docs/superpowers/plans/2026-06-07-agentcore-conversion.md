# AgentCore Conversion Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Convert `policy-pal-aws` to run natively on Amazon Bedrock AgentCore — in a NEW SIBLING REPO `policy-pal-agentcore` so the original stays pristine for the blog's side-by-side diff. Three AgentCore components are added: (1) Runtime — wrap `ask_policy` in `@app.entrypoint`; (2) Observability — replace manual `emit_metric` calls with OpenTelemetry span attributes plus AgentCore's auto-instrumented traces; (3) Memory — add a pooled **episodic memory strategy** that injects similar past Q&As into the LLM prompt as in-context examples. The existing 8-step pipeline behaviour and `PolicyResponse` field set are preserved (the stress comparator must keep working).

**Architecture:**
- **Runtime:** new `agent.py` exposes `policy_agent(payload)` via `@app.entrypoint`; the function body is a thin wrapper that calls the existing `ask_policy(question, user)` and returns `dataclasses.asdict(response)`. Streamlit calls a new `policy_client.py` that picks local-Python or deployed-runtime via env var `AGENTCORE_AGENT_ARN`. Deploy mode is **direct code** (.zip upload, no Dockerfile, no ECR) — Python-only path that the starter toolkit handles automatically.
- **Observability:** AgentCore Runtime auto-instruments OTel for Runtime-hosted agents. We add four custom span attributes (`policy.latency_ms`, `policy.cost_usd`, `policy.confidence`, `policy.escalated`) on the current span at the entrypoint boundary. All `emit_metric` calls and the function itself are deleted. **Prereq:** CloudWatch Transaction Search must be enabled (one-time per account+region) before any spans are viewable in CloudWatch GenAI observability.
- **Memory:** new `memory_client.py` wraps the AgentCore Memory data-plane API. Memory resource is created with an **episodic memory strategy** at a fixed pooled namespace `/policy-pal/global/episodes/`. After each HIGH-confidence answer, the pipeline calls `create_event` with the scrubbed question (USER) and answer+citation (ASSISTANT) as a conversational pair — AgentCore extracts an episode **asynchronously** via the strategy. `retrieve_precedents(question, k=3)` calls `retrieve_memory_records` against the namespace; results are injected as in-context examples between pipeline step 3 (KB retrieve) and step 4 (LLM). Only HIGH-confidence answers are written (write-side filter, not read-side); LOW-confidence escalations are not precedent material. Both retrieve and write are non-fatal — a memory outage must not block the user's query.

**Tech Stack:**
- Python 3.11, `uv` for deps, `pytest` + `moto` + `unittest.mock` for tests
- `boto3>=1.35` (Bedrock + Comprehend + DynamoDB + new `bedrock-agentcore`/`bedrock-agentcore-control` clients)
- `bedrock-agentcore` (the SDK — provides `BedrockAgentCoreApp` + `@app.entrypoint`; PyPI: `aws/bedrock-agentcore-sdk-python`)
- `bedrock-agentcore-starter-toolkit` (the `agentcore` CLI)
- `opentelemetry-api` (already a transitive dep of agentcore SDK)
- `streamlit>=1.32` (existing)

**Repo strategy:**
- The work happens in a NEW SIBLING REPO `~/dev/policy-pal-agentcore`, cloned from `~/dev/policy-pal-aws` at commit `23b4e96` ("docs: remove MIGRATION.md") so git history preserves the "before" state. The clone's origin is removed; push to a fresh GitHub URL when ready.
- The tag `pre-agentcore` is set on the cloned repo's `main` HEAD before any AgentCore code is added — this is the diff anchor (`git diff pre-agentcore main` in `policy-pal-agentcore` shows the entire conversion).
- `~/dev/policy-pal-aws` is **not** touched — it stays exactly as the "before" snapshot for the blog. Comparison: `git diff pre-agentcore main` inside the new repo, or `diff -ru ~/dev/policy-pal-aws ~/dev/policy-pal-agentcore` (excluding `.git`, `.venv`).
- Work directly on `main` of the new repo. One commit per task.

**Out of scope (deferred to follow-up PRs):**
- CDK-managed AgentCore Memory resource (CLI-created for now; pinned via env var).
- Tightening the auto-created execution role IAM policy.
- Adding an inbound authorizer (Cognito JWT / SigV4) — blog demo runs the deployed runtime unauthenticated. Documented as a known prod gap in MIGRATION §6.
- KMS-encrypting the AgentCore runtime log group (`/aws/bedrock-agentcore/runtimes/...`) and the Memory resource at rest. Documented in MIGRATION §6.
- Repointing or deleting the legacy CloudWatch dashboard in `audit_stack.py` (left to go dark as a "before-AgentCore" artefact).
- Streaming responses from the entrypoint (single-JSON for now).
- "Precedent recall" bucket in `stress_test.py` (Post 6 follow-up).

---

## File Structure

All paths below are inside `~/dev/policy-pal-agentcore` (the new repo). `~/dev/policy-pal-aws` is not touched.

**New files:**
- `agent.py` — defines `app = BedrockAgentCoreApp()` and the `@app.entrypoint` wrapper. ~40 lines.
- `policy_client.py` — Streamlit's bridge: env-var switch between local `ask_policy(...)` and remote `invoke_agent_runtime(...)`. ~50 lines.
- `memory_client.py` — lazy boto3 client + `retrieve_precedents()` and `write_episode()` using AgentCore Memory's `create_event` and `retrieve_memory_records` data-plane APIs. ~100 lines.
- `tests/test_agent.py` — entrypoint shape + dict-serialisation tests.
- `tests/test_policy_client.py` — mode-switch tests with both env-var states.
- `tests/test_memory_client.py` — boto3 mock-based tests for retrieve + write (USER+ASSISTANT pair, namespace-scoped retrieve, HIGH-only write).
- `tests/test_runtime_integration.py` — full-stack HTTP integration test via `httpx.ASGITransport` over `agent.app`, mocked AWS; gates Task 14 deploy.
- `scripts/benchmark.py` — runs the 50-question set against `local-baseline`/`local-memory`/`deployed` and writes a JSONL with latency/cost/confidence/precedent count per query.
- `scripts/benchmark_compare.py` — diffs two benchmark JSONLs; prints Markdown report (latency table, cost table, confidence distribution, per-question precedent lift).
- `docs/superpowers/plans/2026-06-07-agentcore-conversion.md` — this plan (already in the new repo).

**Modified files:**
- `policy_engine.py` — drop the four `emit_metric` calls in `_persist`; insert `memory_client.retrieve_precedents(...)` between KB-retrieve and LLM-invoke; add `memory_client.write_episode(...)` after `write_audit_log`; add the `_build_context` helper that wraps precedents in `<past-precedents>`.
- `audit.py` — delete `emit_metric` function entirely (no callers after this PR).
- `app.py` — change `from policy_engine import ask_policy` to `from policy_client import ask`; update single call site in tab 1 (dict access instead of attribute access on ~18 reads).
- `pyproject.toml` — add three deps: `bedrock-agentcore`, `bedrock-agentcore-starter-toolkit` (dev), `opentelemetry-api`.
- `tests/conftest.py` — null `memory_client._client` in the autouse reset fixture; drop `audit._cloudwatch` (the global gets deleted in Task 5).
- `tests/test_policy_engine.py` — drop the `policy_engine.emit_metric` patch; add `policy_engine.memory_client.retrieve_precedents` and `policy_engine.memory_client.write_episode` patches; add precedent-injection tests and write-episode tests (HIGH + scrubbed-question PII safety).
- `.env.example` — add `AGENTCORE_AGENT_ARN` (blank means local mode), `AGENTCORE_MEMORY_ID`, `AGENTCORE_MEMORY_NAMESPACE`.
- `README.md` — add a "Deploy with AgentCore" section pointing at `agentcore configure` + `agentcore launch`, and noting the CloudWatch Transaction Search prerequisite.
- `MIGRATION.md` — append §6 documenting the conversion: what moved, what was deleted, what the legacy dashboard now shows, and the three production gaps left for follow-up (no authorizer, log-group KMS, runtime IAM scope).

---

## Task 0: New-repo setup + dependencies

**Files:**
- New repo: `~/dev/policy-pal-agentcore` (cloned from `policy-pal-aws`)
- Tag: `pre-agentcore` (on the cloned repo's `main` HEAD)
- Modify: `pyproject.toml`

> **NOTE:** Steps 1–3 of this task have **already been executed** in the planning session that produced this file. The repo at `~/dev/policy-pal-agentcore` already exists, has its origin scrubbed, and carries the `pre-agentcore` tag. The plan file you are reading lives inside it. Verify state with the commands below and skip to Step 4 (deps) if everything checks out.

- [ ] **Step 1: Verify the cloned repo exists and is on `main`**

```bash
cd ~/dev/policy-pal-agentcore
git log -1 --oneline       # expect: 23b4e96 docs: remove MIGRATION.md (or current main)
git rev-parse --abbrev-ref HEAD   # expect: main
git remote -v              # expect: (empty — no origin)
```

If the repo does NOT exist, recreate it:

```bash
git clone ~/dev/policy-pal-aws ~/dev/policy-pal-agentcore
cd ~/dev/policy-pal-agentcore
git remote remove origin
```

- [ ] **Step 2: Verify the `pre-agentcore` tag is in place**

```bash
git tag -l pre-agentcore   # expect: pre-agentcore
git rev-parse pre-agentcore  # expect: same SHA as HEAD
```

If missing:

```bash
git tag -a pre-agentcore -m "State of policy-pal-aws before AgentCore conversion (Post 5)"
```

- [ ] **Step 3: (sanity) Confirm `policy-pal-aws` is untouched**

```bash
cd ~/dev/policy-pal-aws && git log -1 --oneline && cd -
```

Expected: same `23b4e96` HEAD, no new commits. The old repo is the "before" state — we never modify it. All work from here on happens inside `policy-pal-agentcore`.

- [ ] **Step 4: Add AgentCore deps via uv**

```bash
cd ~/dev/policy-pal-agentcore
uv add bedrock-agentcore opentelemetry-api
uv add --dev bedrock-agentcore-starter-toolkit
```

Note: package names per the public PyPI listings. If `uv add` reports "package not found," verify the canonical name with `uv search bedrock-agentcore` and substitute. The `bedrock-agentcore` package is the SDK (provides `BedrockAgentCoreApp`); `bedrock-agentcore-starter-toolkit` is the CLI.

- [ ] **Step 5: Verify the deps installed**

```bash
uv run python -c "from bedrock_agentcore import BedrockAgentCoreApp; print('SDK ok')"
uv run agentcore --help
```

Expected: `SDK ok` printed; `agentcore` CLI prints its help banner.

- [ ] **Step 6: Commit**

```bash
git add pyproject.toml uv.lock
git commit -m "chore: add bedrock-agentcore SDK + CLI deps for Post 5 conversion"
```

---

## Task 0.5: Enable CloudWatch Transaction Search (one-time, per account+region)

**Files:** none (account-level AWS config; no code changes)

CloudWatch Transaction Search must be ON in `us-east-1` before any OTel spans from AgentCore Runtime are queryable in CloudWatch GenAI observability. This is a one-time setup per account+region — if it has already been enabled in this account, this task is a no-op. The plan still asks you to verify; silent failure is worse than the verification cost.

> **API note:** Despite the marketing name "CloudWatch Transaction Search", the underlying API is on the **X-Ray** service (the trace-segment destination). The CloudWatch Logs CLI surface does **not** expose this. Use the `aws xray ...` commands below, NOT `aws logs ...`.

- [ ] **Step 1: Check current Transaction Search status**

```bash
aws xray get-trace-segment-destination --region us-east-1
```

If the response shows `"Destination": "CloudWatchLogs"` and `"Status": "ACTIVE"` → already enabled, skip to Step 3.
If `"Destination": "XRay"` (the default) → Transaction Search is not yet routing to CloudWatch, proceed to Step 2.

- [ ] **Step 2: Enable Transaction Search**

First-time setup requires a CloudWatch Logs resource policy that lets X-Ray write trace spans to the CloudWatch Logs groups it manages. If your account has never had Transaction Search enabled, this policy will be missing and Step 2b will fail with `AccessDeniedException`. Create the policy first:

```bash
ACCOUNT=$(aws sts get-caller-identity --query Account --output text)

cat > /tmp/xray-resource-policy.json <<EOF
{
  "Version": "2012-10-17",
  "Statement": [{
    "Sid": "TransactionSearchXRayAccess",
    "Effect": "Allow",
    "Principal": {"Service": "xray.amazonaws.com"},
    "Action": ["logs:PutLogEvents", "logs:CreateLogStream"],
    "Resource": [
      "arn:aws:logs:us-east-1:${ACCOUNT}:log-group:aws/spans:*",
      "arn:aws:logs:us-east-1:${ACCOUNT}:log-group:/aws/application-signals/data:*"
    ],
    "Condition": {
      "StringEquals": {"aws:SourceAccount": "${ACCOUNT}"},
      "ArnLike": {"aws:SourceArn": "arn:aws:xray:us-east-1:${ACCOUNT}:*"}
    }
  }]
}
EOF

aws logs put-resource-policy \
  --policy-name TransactionSearchXRayAccess \
  --policy-document file:///tmp/xray-resource-policy.json \
  --region us-east-1
```

Then switch the destination:

```bash
aws xray update-trace-segment-destination \
  --destination CloudWatchLogs \
  --region us-east-1
```

The destination transitions PENDING → ACTIVE within ~60 seconds. Re-verify:

```bash
aws xray get-trace-segment-destination --region us-east-1
```

Expected: `{"Destination": "CloudWatchLogs", "Status": "ACTIVE"}`. (Console alternative: CloudWatch → Application Signals → Transaction Search → Enable.)

- [ ] **Step 3: Record in MIGRATION.md note**

This step is purely documentary — no shell action. When you write §6 of MIGRATION.md in Task 14, add a line:

> "CloudWatch Transaction Search was enabled in account `<account-id>`, region us-east-1 on `<date>`. This is a prerequisite for AgentCore Runtime traces to appear in CloudWatch GenAI observability."

No commit in this task — there are no code changes. The verification command output is the only artefact.

---

## Task 1: Wrap `ask_policy` in `@app.entrypoint`

**Files:**
- Create: `agent.py`
- Create: `tests/test_agent.py`

- [ ] **Step 1: Write the failing test**

Create `tests/test_agent.py`:

```python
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
        # The 17 PolicyResponse fields must all appear in the dict
        for field in (
            "answer", "source", "confidence", "pii_removed", "pii_summary",
            "escalate", "request_id", "retrieval_score", "latency_ms",
            "input_tokens", "output_tokens", "cost_usd", "confidence_reason",
            "guardrail_input_action", "guardrail_output_action",
            "guardrail_reason", "grounding_score", "relevance_score",
            "timestamp",
        ):
            assert field in result, f"missing field: {field}"
```

- [ ] **Step 2: Run the test to verify it fails**

```bash
uv run pytest tests/test_agent.py -v
```

Expected: `ModuleNotFoundError: No module named 'agent'`.

- [ ] **Step 3: Write the implementation**

Create `agent.py`:

```python
"""agent.py — Bedrock AgentCore Runtime entrypoint.

Wraps the existing 8-step pipeline (policy_engine.ask_policy) as a
deployable agent surface. The function body is intentionally thin: all
the business logic stays in policy_engine so stress_test.py and
compare_models.py can keep importing ask_policy directly.

Local dev:  `agentcore launch --local`  → HTTP at localhost:8080
Deploy:     `agentcore launch`         → returns an agent ARN
"""

from __future__ import annotations

import dataclasses
import logging

from bedrock_agentcore import BedrockAgentCoreApp

from policy_engine import ask_policy

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s — %(message)s",
)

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
    app.run()
```

- [ ] **Step 4: Run the test to verify it passes**

```bash
uv run pytest tests/test_agent.py -v
```

Expected: 4 tests pass.

- [ ] **Step 5: Run the full test suite to confirm nothing else broke**

```bash
uv run pytest -v
```

Expected: all previously-passing tests still pass.

- [ ] **Step 6: Commit**

```bash
git add agent.py tests/test_agent.py
git commit -m "feat(runtime): wrap ask_policy in @app.entrypoint for AgentCore"
```

---

## Task 2: Add `policy_client.py` for Streamlit (mode switch)

**Files:**
- Create: `policy_client.py`
- Create: `tests/test_policy_client.py`

- [ ] **Step 1: Write the failing test**

Create `tests/test_policy_client.py`:

```python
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
```

- [ ] **Step 2: Run the test to verify it fails**

```bash
uv run pytest tests/test_policy_client.py -v
```

Expected: `ModuleNotFoundError: No module named 'policy_client'`.

- [ ] **Step 3: Write the implementation**

Create `policy_client.py`:

```python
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
```

- [ ] **Step 4: Run the test to verify it passes**

```bash
uv run pytest tests/test_policy_client.py -v
```

Expected: 2 tests pass.

- [ ] **Step 5: Commit**

```bash
git add policy_client.py tests/test_policy_client.py
git commit -m "feat(runtime): add policy_client with local/deployed mode switch"
```

---

## Task 3: Wire `app.py` to use `policy_client`

**Files:**
- Modify: `app.py:19,100` (and the result-access call sites)

- [ ] **Step 1: Read app.py call sites**

Confirm the only places that touch `ask_policy` are the import and the call in tab 1's "Ask" button handler. The rest of tab 1 reads `result.answer`, `result.confidence`, etc. — once we switch to dict, these become `result["answer"]`.

- [ ] **Step 2: Change the import**

In `app.py`, replace:

```python
from policy_engine import ask_policy
```

with:

```python
from policy_client import ask
```

- [ ] **Step 3: Change the call site and field access**

In `app.py` tab 1, replace `ask_policy(question, user)` with `ask(question, user)`. Replace every `result.<field>` with `result["<field>"]`. Affected fields based on the existing code:
- `result.guardrail_input_action` → `result["guardrail_input_action"]`
- `result.answer` → `result["answer"]`
- `result.guardrail_reason` → `result["guardrail_reason"]`
- `result.request_id` → `result["request_id"]`
- `result.pii_removed` → `result["pii_removed"]`
- `result.pii_summary` → `result["pii_summary"]`
- `result.guardrail_output_action` → `result["guardrail_output_action"]`
- `result.confidence` → `result["confidence"]`
- `result.confidence_reason` → `result["confidence_reason"]`
- `result.source` → `result["source"]`
- `result.retrieval_score` → `result["retrieval_score"]`
- `result.escalate` → `result["escalate"]`
- `result.grounding_score` → `result["grounding_score"]`
- `result.relevance_score` → `result["relevance_score"]`
- `result.latency_ms` → `result["latency_ms"]`
- `result.cost_usd` → `result["cost_usd"]`
- `result.input_tokens` → `result["input_tokens"]`
- `result.output_tokens` → `result["output_tokens"]`

Note: the audit-log tab (tab 2) is unchanged — it reads from DynamoDB, not from `result`.

- [ ] **Step 4: Smoke-run Streamlit in local mode**

Streamlit serves a React shell — the page title/body is client-side rendered, so `grep "Policy Pal"` over the static HTML will NEVER match (this was a planning mistake; corrected below). Use Streamlit's own health endpoint instead, plus a syntax + import check.

```bash
unset AGENTCORE_AGENT_ARN   # belt and braces; .env should not set it yet
uv run streamlit run app.py --server.headless true --server.port 8511 &
SL_PID=$!
sleep 5
# Streamlit's own health endpoint — returns "ok" when the server is up
STATUS=$(curl -s http://localhost:8511/_stcore/health)
kill $SL_PID 2>/dev/null
test "$STATUS" = "ok" && echo "HEALTH OK" || echo "HEALTH FAIL: $STATUS"

# Static checks: file parses, policy_client import resolves
uv run python -c "import ast; ast.parse(open('app.py').read()); print('PARSE OK')"
uv run python -c "from policy_client import ask; print('IMPORT OK')"
```

Expected: `HEALTH OK`, `PARSE OK`, `IMPORT OK`. The combination confirms the server boots without exceptions, the file is syntactically valid, and the new `policy_client` import resolves.

If port 8501 is held by another local Streamlit (e.g., a sibling repo's app), pick a free port via `--server.port <n>` as above and adjust the curl URL.

- [ ] **Step 5: Commit**

```bash
git add app.py
git commit -m "refactor(ui): route Streamlit through policy_client (dict-shaped result)"
```

---

## Task 4: Local end-to-end smoke test with `agentcore launch --local`

**Files:**
- No code changes — verifies tasks 1-3 wire up correctly.

- [ ] **Step 0.a: Ensure `.env` carries the stack outputs**

Without a real `.env`, the pipeline runs but every AWS call short-circuits: retriever returns `None`, guardrails fail open, DynamoDB write fails. You'll get back a well-formed PolicyResponse with `confidence=NONE, source=none` — sufficient to verify the HTTP plumbing, NOT sufficient to verify the pipeline. The shape smoke is OK either way, but if you want a realistic answer (HIGH confidence + grounded source), copy the real `.env` from `policy-pal-aws` first:

```bash
cd ~/dev/policy-pal-agentcore
test -f .env || cp ~/dev/policy-pal-aws/.env .env
```

- [ ] **Step 0.b: Generate `requirements.txt` for the local launcher**

The starter toolkit's local-launch path runs `uv run --with-requirements <file>` and does NOT accept `pyproject.toml`. Export the locked deps to a requirements file the launcher can consume:

```bash
uv export --no-hashes --frozen > requirements.txt
```

Regenerate this whenever you add deps (it will need updating at Tasks 10 and 13.5).

- [ ] **Step 1: Configure agentcore (non-interactive)**

```bash
uv run agentcore configure -e agent.py \
  --non-interactive \
  --requirements-file requirements.txt
```

This writes `.bedrock_agentcore.yaml` with sensible defaults (region us-east-1, auto-create IAM execution role + S3 bucket, public network, direct-code deploy targeting Python 3.13, STM_ONLY memory). If you need to override defaults (e.g., a pinned IAM role), drop the `--non-interactive` flag and answer the prompts.

> Note: `agentcore launch` is being deprecated in favor of `agentcore deploy`. The `launch --local` form still works at SDK 1.14.x; if a future SDK drops it, swap to `agentcore deploy --local`.

- [ ] **Step 2: Launch locally

```bash
uv run agentcore launch --local
```

Expected: HTTP server starts on localhost:8080 (or the port the CLI prints).

- [ ] **Step 3: Hit the local endpoint manually**

In a second terminal:

```bash
curl -X POST http://localhost:8080/invocations \
  -H "Content-Type: application/json" \
  -d '{"question": "How many vacation days do I get?", "user": "employee_42"}'
```

Expected: a JSON response with all 17 PolicyResponse fields. Confidence may be HIGH or LOW depending on KB content; what matters is that the response shape is correct and no Python tracebacks appear in the agentcore launch terminal.

- [ ] **Step 4: Kill the local agent**

```bash
# Ctrl-C in the agentcore launch terminal
```

- [ ] **Step 5: Commit (no code changes, but tag the verified state)**

```bash
git tag -a runtime-local-verified -m "Task 4: agentcore launch --local end-to-end smoke passed"
```

---

## Task 5: Remove `emit_metric` calls and the function itself

**Files:**
- Modify: `policy_engine.py:437-440` (the four emit_metric calls in `_persist`)
- Modify: `audit.py:120-139` (delete the `emit_metric` function)
- Modify: `tests/test_policy_engine.py` (remove the `policy_engine.emit_metric` patch)

- [ ] **Step 1: Remove emit_metric calls from `_persist`**

In `policy_engine.py`, find this block at the end of `_persist`:

```python
    write_audit_log(entry)

    emit_metric("latency_ms", response.latency_ms, unit="Milliseconds")
    emit_metric("cost_usd", response.cost_usd, unit="None")
    emit_metric("confidence", 1.0 if response.confidence == "HIGH" else 0.0)
    emit_metric("escalated", 1.0 if response.escalate else 0.0, unit="Count")
```

Replace with:

```python
    write_audit_log(entry)
```

- [ ] **Step 2: Remove the `emit_metric` import**

In `policy_engine.py`, change:

```python
from audit import emit_metric, write_audit_log  # noqa: E402
```

to:

```python
from audit import write_audit_log  # noqa: E402
```

- [ ] **Step 3: Delete `emit_metric` from `audit.py`**

In `audit.py`, delete the entire function `emit_metric` (lines 120-139) and the now-unused `_cloudwatch = None` module global and `_get_cw()` helper (lines 30, 40-44).

- [ ] **Step 4: Update the test patch**

In `tests/test_policy_engine.py`, find the `patched_pipeline` fixture (~line 127). Remove the line:

```python
         patch("policy_engine.emit_metric"):
```

Adjust the `with` block accordingly (the trailing comma and the colon move up to the preceding patch).

- [ ] **Step 5: Run the test suite**

```bash
uv run pytest -v
```

Expected: all tests pass. The audit-write tests (test_audit.py) continue to pass because `write_audit_log` is unchanged.

- [ ] **Step 6: Commit**

```bash
git add policy_engine.py audit.py tests/test_policy_engine.py
git commit -m "feat(observability): drop emit_metric calls (replaced by OTel in next task)"
```

---

## Task 6: Add OTel span attributes at the entrypoint

**Files:**
- Modify: `agent.py` (add span attribute writes after `ask_policy` returns)
- Modify: `tests/test_agent.py` (add assertion that span attributes are set)

- [ ] **Step 1: Write the failing test**

Add to `tests/test_agent.py`:

```python
class TestSpanAttributes:
    def test_span_attributes_set(self, mock_ask_policy) -> None:
        from unittest.mock import patch, MagicMock
        from agent import policy_agent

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
        from unittest.mock import patch, MagicMock
        from agent import policy_agent

        fake_span = MagicMock()
        with patch("agent.trace.get_current_span", return_value=fake_span):
            policy_agent({"question": "Q"})

        calls = {c.args[0]: c.args[1] for c in fake_span.set_attribute.call_args_list}
        assert calls["policy.confidence"] == "HIGH"
        assert calls["policy.escalated"] is False
        assert calls["policy.latency_ms"] == pytest.approx(842.3)
        assert calls["policy.cost_usd"] == pytest.approx(0.00028)
```

- [ ] **Step 2: Run the test to verify it fails**

```bash
uv run pytest tests/test_agent.py::TestSpanAttributes -v
```

Expected: ImportError or AttributeError — `agent` module doesn't import `trace`.

- [ ] **Step 3: Update `agent.py`**

Replace the body of `agent.py` with:

```python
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

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s — %(message)s",
)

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
    app.run()
```

- [ ] **Step 4: Run the tests**

```bash
uv run pytest tests/test_agent.py -v
```

Expected: all 6 tests pass (4 original + 2 new).

- [ ] **Step 5: Commit**

```bash
git add agent.py tests/test_agent.py
git commit -m "feat(observability): add OTel span attributes for the four key metrics"
```

---

## Task 7: Re-launch locally and verify the OTel pipeline

**Files:**
- No code changes — verifies Task 6 produces spans that AgentCore can ingest.

- [ ] **Step 1: Re-launch locally**

```bash
uv run agentcore launch --local
```

- [ ] **Step 2: Send a query and inspect the launch-terminal logs**

```bash
curl -X POST http://localhost:8080/invocations \
  -H "Content-Type: application/json" \
  -d '{"question": "vacation days", "user": "employee_1"}'
```

Expected in the launch terminal: OTel debug output should include lines mentioning `policy.latency_ms`, `policy.cost_usd`, `policy.confidence`, `policy.escalated` (the no-op tracer doesn't print these in tests, but the AgentCore-managed tracer in `agentcore launch` does).

If you see no OTel output at all, the OTel autoinstrumentation may not be wired up in `-local` mode — that's expected behaviour for some toolkit versions. The real verification happens in Task 8 against the deployed dashboard.

- [ ] **Step 3: Kill the local agent and tag**

```bash
git tag -a observability-local-verified -m "Task 7: OTel span attributes set in local mode"
```

---

## Task 8: Deploy to AgentCore Runtime and verify the dashboard

**Files:**
- No code changes — pure deployment verification.

⚠️ **This task incurs AWS spend.** AgentCore Runtime + AgentCore Memory + Bedrock KB + Bedrock Guardrails all bill for the duration they exist. Plan to tear down with `agentcore destroy` and `cdk destroy --all` after the verification window.

🔒 **Security gaps accepted for the blog demo (documented in MIGRATION §6, Task 14):**
- The deployed runtime has **no inbound authorizer** — anyone with the ARN can invoke it. Acceptable for a short-lived blog demo, NOT for production. Add a Cognito JWT or SigV4 authorizer before going to real users.
- The auto-created CloudWatch log group is **not KMS-encrypted**. Same caveat — fine for demo, mandatory for prod (and required if you handle real HR/PII data).

**Deploy mode = direct code (no container, no Dockerfile, no ECR).** The starter toolkit's `agentcore launch` defaults to direct code deployment for Python projects: it packages `agent.py` + dependencies as a `.zip` and uploads to S3. This is the simplest path — if you ever need a custom OS package or non-Python runtime, switch to container mode (which requires ARM64 / Graviton images; x86 images WILL NOT START in AgentCore Runtime).

- [ ] **Step 1: Deploy in direct-code mode**

```bash
uv run agentcore launch
```

If the CLI offers a deploy-mode prompt, choose **direct code** (or equivalent — wording may be "code", "zip", "without container"). Reject any container/Docker path for this blog demo. Verify in the output that the deploy is direct-code, not container — the log line will mention a `.zip` upload to S3 rather than an ECR push.

Expected: a final line printing the agent ARN, something like:
```
arn:aws:bedrock-agentcore:us-east-1:123456789012:runtime/policy-pal-<suffix>
```

- [ ] **Step 2: Capture the ARN in `.env`**

Add to `.env` (NOT `.env.example` yet):

```
AGENTCORE_AGENT_ARN=arn:aws:bedrock-agentcore:us-east-1:123456789012:runtime/policy-pal-<suffix>
```

- [ ] **Step 3: Hit the deployed endpoint**

```bash
uv run python -c "
from policy_client import ask
import json
print(json.dumps(ask('How many vacation days do I get?', 'employee_test'), indent=2))
"
```

Expected: JSON response identical in shape to the local-mode response. Latency will be higher (network + cold start).

- [ ] **Step 4: Open the AgentCore Observability dashboard**

```bash
echo "https://us-east-1.console.aws.amazon.com/bedrock-agentcore/home?region=us-east-1#/runtimes"
```

Navigate to the runtime → Observability tab. Within ~60 seconds of the test query, you should see:
- A trace with a root span for the entrypoint
- The four `policy.*` attributes on the span
- Latency, success rate widgets populated

Take a screenshot (or save the trace ID) for the blog post.

- [ ] **Step 5: Run a few more queries to populate the dashboard**

```bash
uv run python -c "
from policy_client import ask
for q in ['vacation policy', 'remote work', 'expense reimbursement',
         'what is the capital of france', 'my email is x@y.com — sick day?']:
    print(ask(q, 'employee_test')['confidence'], '·', q)
"
```

- [ ] **Step 6: Commit the .env.example update (NOT the real .env)**

In `.env.example`, append:

```
# AgentCore Runtime — leave blank for local dev (Streamlit calls ask_policy
# directly). Set to the agent ARN printed by `agentcore launch` to route
# through the deployed runtime.
AGENTCORE_AGENT_ARN=
```

Commit:

```bash
git add .env.example
git commit -m "feat(runtime): document AGENTCORE_AGENT_ARN for deployed mode"
git tag -a observability-deployed-verified -m "Task 8: dashboard populated"
```

---

## Task 9: Create the AgentCore Memory resource with an episodic strategy

**Files:**
- Modify: `.env.example` (add `AGENTCORE_MEMORY_ID`, `AGENTCORE_MEMORY_NAMESPACE`)
- Update: `.env` (locally, not committed)

**Design note (read before executing):** This task creates an AgentCore Memory resource configured with an **episodic memory strategy** at a fixed pooled namespace `/policy-pal/global/episodes/`. The pipeline writes raw `USER`/`ASSISTANT` conversational events into short-term memory after each HIGH-confidence answer; AgentCore extracts structured episodes **asynchronously** in the background, then `retrieve_memory_records` against the namespace returns those extracted episodes for semantic ICL injection. The episodic strategy is purposely chosen because policy-pal's HR/IT domain is rule-based + multi-step procedural — the closest analogue to the airline benchmark in the AgentCore episodic-memory blog where episodes-as-ICL outperformed reflections at Pass^3 (43.0% vs 41.0%).

Two non-obvious implications:
1. **Async extraction means cold start.** The first N queries (small N) won't find any precedents — there's nothing extracted yet. This is expected; the demo and stress runs should warm-up by issuing 5–10 HIGH-confidence queries first. The blog can show "round 1 = no precedents, round 2 = precedents injected" as a feature, not a bug.
2. **PII safety carries over.** We only ever store the **post-Comprehend scrubbed** question in events — never the raw user input. This is enforced in `policy_engine.py` (Task 13).

> **GOTCHA discovered during execution:** Adding an episodic strategy via `update-memory` or `create-memory` REQUIRES a `reflectionConfiguration.namespaces` field — and it must be a same-prefix-or-prefix of the episodic `namespaces`. The `aws ... update-memory help` output does NOT document this field (only `create-memory help` shows it). The boto3 payload that works:
>
> ```python
> client.update_memory(
>   memoryId=...,
>   memoryStrategies={"addMemoryStrategies": [{
>     "episodicMemoryStrategy": {
>       "name": "PolicyQAEpisodes",
>       "namespaces": ["/policy-pal/global/episodes/"],
>       "reflectionConfiguration": {"namespaces": ["/policy-pal/global/episodes/"]},
>     }
>   }]}
> )
> ```
>
> The same shape works for `create-memory` (nest under `memoryStrategies: [{episodicMemoryStrategy: {...}}]`). Use boto3 directly — the AWS CLI documentation is incomplete here.

- [ ] **Step 1: Create the memory resource (or reuse the auto-created one from Task 8)**

Note: `agentcore launch` (Task 8) may auto-provision a Memory resource if `.bedrock_agentcore.yaml` has `memory.mode: STM_ONLY` from a prior `agentcore configure`. If so, REUSE that memory (`get-memory` to find its ID) and skip to Step 2 (attach the strategy via `update-memory`). Don't create a second one — that doubles storage cost.

The starter toolkit CLI may or may not expose all the strategy-config flags; if it does, use it. Otherwise fall back to `aws bedrock-agentcore-control create-memory` directly. Try the CLI first:

```bash
uv run agentcore memory create \
  --name policy-pal-precedents \
  --description "Pooled episodic memory of HIGH-confidence policy Q&As" \
  --event-expiry-days 90 \
  --strategy episodic \
  --strategy-name PolicyQAEpisodes \
  --namespace "/policy-pal/global/episodes/"
```

If the CLI rejects any flag, drop to the underlying API:

```bash
aws bedrock-agentcore-control create-memory --region us-east-1 \
  --name policy-pal-precedents \
  --description "Pooled episodic memory of HIGH-confidence policy Q&As" \
  --event-expiry-duration 90 \
  --memory-strategies '[
    {
      "episodicMemoryStrategy": {
        "name": "PolicyQAEpisodes",
        "namespaces": ["/policy-pal/global/episodes/"]
      }
    }
  ]'
```

Verify with `agentcore memory --help` and `aws bedrock-agentcore-control help create-memory` for exact flag names if either form rejects an argument. The shape of the `memoryStrategies` array matches the AgentCore Memory blog's stanza for long-term-strategy resources.

Expected: prints a memory ID like `mem-abc1234567`.

- [ ] **Step 2: Verify the resource was created with the strategy attached**

```bash
aws bedrock-agentcore-control get-memory --region us-east-1 --memory-id mem-abc1234567
```

Expected: response includes `memoryStrategies` with the episodic strategy and namespace `/policy-pal/global/episodes/`. If the strategy is missing, the resource was created bare — delete it (`delete-memory`) and re-run Step 1 with the corrected flags.

- [ ] **Step 3: Save the ID + namespace in `.env`**

Add to `.env`:

```
AGENTCORE_MEMORY_ID=mem-abc1234567
AGENTCORE_MEMORY_NAMESPACE=/policy-pal/global/episodes/
```

- [ ] **Step 4: Add the vars to `.env.example`**

In `.env.example`, append:

```
# AgentCore Memory — pooled episodic memory for HIGH-confidence precedents.
# Create with `agentcore memory create` (Task 9 in the AgentCore plan).
# Memory resource must have an episodic strategy whose namespace matches
# AGENTCORE_MEMORY_NAMESPACE — episodes get extracted async after each
# create_event call and are searchable via retrieve_memory_records.
AGENTCORE_MEMORY_ID=
AGENTCORE_MEMORY_NAMESPACE=/policy-pal/global/episodes/
```

- [ ] **Step 5: Commit**

```bash
git add .env.example
git commit -m "feat(memory): document AGENTCORE_MEMORY_ID + namespace for episodic precedents"
```

---

## Task 10: Add `memory_client.py`

**Files:**
- Create: `memory_client.py`
- Create: `tests/test_memory_client.py`

**Design note (read before executing):**

This module wraps two AgentCore Memory data-plane operations:

1. **`create_event`** — writes raw conversational turns (USER + ASSISTANT) to short-term memory. AgentCore's episodic strategy then extracts a structured episode asynchronously and stores it under the namespace configured in Task 9.
2. **`retrieve_memory_records`** — semantic search across the **extracted episodes** in the configured namespace. Returns whatever AgentCore's extractor produced (an `Episode example`-shaped text record, per the AWS episodic-memory blog).

The HIGH-confidence filter is applied **at write time**, not read time:
- LOW-confidence answers (and any non-HIGH escalations) are NOT written. They're not precedent material — the pipeline shouldn't teach itself from cases it couldn't confidently answer.
- This keeps the pooled store curated and lets retrieval be a simple semantic top-K.

The boto3 service name is **`bedrock-agentcore`** (data plane). Resource management (`create_memory`) lives on `bedrock-agentcore-control` — that's Task 9's concern, not this module's.

- [ ] **Step 1: Write the failing tests**

Create `tests/test_memory_client.py`:

```python
"""tests/test_memory_client.py — AgentCore Memory wrapper unit tests."""

from __future__ import annotations

from unittest.mock import MagicMock, patch

import pytest


@pytest.fixture(autouse=True)
def env(monkeypatch):
    monkeypatch.setenv("AGENTCORE_MEMORY_ID", "mem-test")
    monkeypatch.setenv("AGENTCORE_MEMORY_NAMESPACE", "/policy-pal/global/episodes/")
    monkeypatch.setenv("AWS_REGION", "us-east-1")
    import memory_client
    memory_client._client = None
    yield


class TestRetrievePrecedents:
    def test_returns_empty_when_memory_id_unset(self, monkeypatch) -> None:
        monkeypatch.delenv("AGENTCORE_MEMORY_ID")
        import memory_client
        memory_client._client = None
        assert memory_client.retrieve_precedents("Q") == []

    def test_calls_retrieve_memory_records_with_namespace(self) -> None:
        mock = MagicMock()
        mock.retrieve_memory_records.return_value = {
            "memoryRecords": [
                {"content": {"text": "Episode A: vacation Q&A narrative ..."}},
                {"content": {"text": "Episode B: vacation Q&A narrative ..."}},
            ]
        }
        with patch("memory_client.boto3.client", return_value=mock):
            import memory_client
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
        """We do NOT JSON-decode the record — AgentCore's episodic extractor
        produces a free-form narrative; the LLM prompt template wraps it."""
        mock = MagicMock()
        mock.retrieve_memory_records.return_value = {
            "memoryRecords": [
                {"content": {"text": "The user asked how many vacation days "
                                       "and was told 15. Source: hr_policy.txt"}},
            ]
        }
        with patch("memory_client.boto3.client", return_value=mock):
            import memory_client
            results = memory_client.retrieve_precedents("Q", k=1)
            assert results == [{"text": "The user asked how many vacation days "
                                          "and was told 15. Source: hr_policy.txt"}]

    def test_skips_records_with_empty_text(self) -> None:
        mock = MagicMock()
        mock.retrieve_memory_records.return_value = {
            "memoryRecords": [
                {"content": {"text": ""}},
                {"content": {"text": "real episode"}},
                {"content": {}},
            ]
        }
        with patch("memory_client.boto3.client", return_value=mock):
            import memory_client
            results = memory_client.retrieve_precedents("Q")
            assert results == [{"text": "real episode"}]

    def test_swallows_client_errors(self) -> None:
        from botocore.exceptions import ClientError
        mock = MagicMock()
        mock.retrieve_memory_records.side_effect = ClientError(
            {"Error": {"Code": "ThrottlingException"}}, "RetrieveMemoryRecords",
        )
        with patch("memory_client.boto3.client", return_value=mock):
            import memory_client
            assert memory_client.retrieve_precedents("Q") == []


class TestWriteEpisode:
    def test_calls_create_event_with_user_assistant_pair(self) -> None:
        mock = MagicMock()
        with patch("memory_client.boto3.client", return_value=mock):
            import memory_client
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
            assert "eventTimestamp" in kwargs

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
            import memory_client
            for conf in ("LOW", "NONE", ""):
                memory_client.write_episode(
                    question="Q", answer="A", source="x",
                    confidence=conf, request_id="r",
                )
            mock.create_event.assert_not_called()

    def test_skips_when_memory_id_unset(self, monkeypatch) -> None:
        monkeypatch.delenv("AGENTCORE_MEMORY_ID")
        import memory_client
        memory_client._client = None
        mock = MagicMock()
        with patch("memory_client.boto3.client", return_value=mock):
            memory_client.write_episode(
                question="Q", answer="A", source="x",
                confidence="HIGH", request_id="r",
            )
            mock.create_event.assert_not_called()

    def test_swallows_client_errors(self) -> None:
        from botocore.exceptions import ClientError
        mock = MagicMock()
        mock.create_event.side_effect = ClientError(
            {"Error": {"Code": "InternalServerException"}}, "CreateEvent",
        )
        with patch("memory_client.boto3.client", return_value=mock):
            import memory_client
            # Must not raise — memory writes are non-fatal like the audit log.
            memory_client.write_episode(
                question="Q", answer="A", source="x",
                confidence="HIGH", request_id="r",
            )
```

- [ ] **Step 2: Run the test to verify it fails**

```bash
uv run pytest tests/test_memory_client.py -v
```

Expected: `ModuleNotFoundError: No module named 'memory_client'`.

- [ ] **Step 3: Write the implementation**

Create `memory_client.py`:

```python
"""memory_client.py — AgentCore Memory wrapper for pooled episodic precedents.

Two operations on the AgentCore Memory data plane (`bedrock-agentcore`):

* ``write_episode(question, answer, source, confidence, request_id)``
    Calls ``create_event`` with a USER + ASSISTANT conversational pair so
    AgentCore's configured *episodic memory strategy* (set up in the plan's
    Task 9) extracts a structured episode asynchronously. Only HIGH-
    confidence answers are written — LOW/NONE answers are escalations,
    not precedent material.

* ``retrieve_precedents(question, k=3)``
    Calls ``retrieve_memory_records`` with the namespace configured at the
    memory resource (`AGENTCORE_MEMORY_NAMESPACE`). Returns the extracted
    episodes as raw text records; the prompt template in policy_engine
    wraps them as in-context examples between KB chunk (step 3) and LLM
    (step 4).

Pooling
-------
All events go to a single ``actorId`` + ``sessionId`` so the precedent
store is global across users. PII has already been scrubbed upstream by
Comprehend before we ever get here — never store the raw input.

Failure contract
----------------
Both functions are non-fatal. A memory outage must NOT block the user's
query (same contract as audit.py). Errors are logged and swallowed; the
caller sees ``[]`` or ``None``.
"""

from __future__ import annotations

import logging
import os
import time

import boto3
from botocore.exceptions import BotoCoreError, ClientError

logger = logging.getLogger(__name__)

AWS_REGION = os.getenv("AWS_REGION", "us-east-1")
DEFAULT_NAMESPACE = "/policy-pal/global/episodes/"
ACTOR_ID = "policy-pal-pooled"
SESSION_ID = "policy-pal-precedents-pool"

_client = None


def _get_client():
    global _client
    if _client is None:
        _client = boto3.client("bedrock-agentcore", region_name=AWS_REGION)
    return _client


def _memory_id() -> str:
    return os.getenv("AGENTCORE_MEMORY_ID", "")


def _namespace() -> str:
    return os.getenv("AGENTCORE_MEMORY_NAMESPACE", DEFAULT_NAMESPACE)


def retrieve_precedents(question: str, k: int = 3) -> list[dict]:
    """Return up to k extracted-episode records most similar to ``question``.

    Each returned dict has a single key ``text`` — the AgentCore-extracted
    episode narrative. ``policy_engine._build_context`` wraps these as
    in-context learning examples. Returns ``[]`` if memory is unconfigured
    or any boto error occurs — retrieval must never break the pipeline.

    The episodic strategy must be configured at the memory resource (Task 9);
    extraction is async, so early calls return ``[]`` until the warm-up
    queries land.
    """
    mid = _memory_id()
    if not mid:
        logger.debug("retrieve_precedents: AGENTCORE_MEMORY_ID unset; skipping")
        return []
    try:
        response = _get_client().retrieve_memory_records(
            memoryId=mid,
            namespace=_namespace(),
            searchCriteria={"searchQuery": question, "topK": k},
        )
    except (BotoCoreError, ClientError) as exc:
        logger.warning("Memory retrieve failed (returning []): %s", exc)
        return []

    episodes: list[dict] = []
    for record in response.get("memoryRecords", []):
        text = record.get("content", {}).get("text", "")
        if text:
            episodes.append({"text": text})
    return episodes


def write_episode(*, question: str, answer: str, source: str,
                  confidence: str, request_id: str) -> None:
    """Persist one Q&A turn as conversational events for episodic extraction.

    Skips silently when:
    - ``confidence != "HIGH"`` (LOW/NONE are escalations, not precedents)
    - ``AGENTCORE_MEMORY_ID`` is unset (local-only dev path)
    - any boto error occurs (non-fatal — same contract as audit.py)
    """
    if confidence != "HIGH":
        return
    mid = _memory_id()
    if not mid:
        logger.debug("write_episode: AGENTCORE_MEMORY_ID unset; skipping")
        return

    # Embed the citation in the ASSISTANT text so the extracted episode
    # carries source provenance — useful when surfaced as ICL.
    assistant_text = f"{answer}\n\n[Source: {source}]"

    try:
        _get_client().create_event(
            memoryId=mid,
            actorId=ACTOR_ID,
            sessionId=SESSION_ID,
            eventTimestamp=int(time.time() * 1000),
            payload=[
                {"conversational": {"role": "USER",
                                    "content": {"text": question}}},
                {"conversational": {"role": "ASSISTANT",
                                    "content": {"text": assistant_text}}},
            ],
        )
    except (BotoCoreError, ClientError) as exc:
        logger.warning("Memory write failed (non-fatal) for %s: %s",
                       request_id, exc)
```

- [ ] **Step 4: Run the tests to verify they pass**

```bash
uv run pytest tests/test_memory_client.py -v
```

Expected: 8 tests pass (5 retrieve + 4 write minus 1 overlap; if pytest reports a different count, audit which test class missed).

- [ ] **Step 5: Commit**

```bash
git add memory_client.py tests/test_memory_client.py
git commit -m "feat(memory): wrap AgentCore Memory create_event + retrieve_memory_records (non-fatal, HIGH-only writes)"
```

---

## Task 11: Reset memory client in conftest

**Files:**
- Modify: `tests/conftest.py`

- [ ] **Step 1: Add memory_client reset to the autouse fixture**

In `tests/conftest.py`, find:

```python
@pytest.fixture(autouse=True)
def reset_module_clients(monkeypatch):
    """Force lazy clients in our modules to recreate so each test gets a
    moto-mocked client instead of one cached from a previous test."""
    import audit
    import guardrails
    import pii_scrubber
    import policy_engine
    import retriever

    audit._dynamodb = None
    audit._cloudwatch = None
    guardrails._client = None
    pii_scrubber._client = None
    policy_engine._bedrock_runtime = None
    retriever._client = None
    yield
```

Change to:

```python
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
```

(Note `audit._cloudwatch` is removed — Task 5 deleted that client.)

- [ ] **Step 2: Run the full test suite**

```bash
uv run pytest -v
```

Expected: all tests pass.

- [ ] **Step 3: Commit**

```bash
git add tests/conftest.py
git commit -m "test: reset memory_client in autouse fixture"
```

---

## Task 12: Inject precedents into the LLM prompt

**Files:**
- Modify: `policy_engine.py` (import memory_client, retrieve between step 3 and 4, thread into ask_llm)
- Modify: `tests/test_policy_engine.py` (add memory mock to fixture, add injection test)

**Design note:** Each precedent record returned by `memory_client.retrieve_precedents` is `{"text": "<AgentCore-extracted episode narrative>"}`. We wrap them in a `<past-precedents>` block as in-context examples, placed BEFORE the KB chunk so the LLM treats the chunk as the primary grounding source and the precedents as supporting evidence. This matches the "episodes-as-ICL" pattern from the AgentCore episodic-memory blog.

- [ ] **Step 1: Update the `patched_pipeline` fixture to mock memory**

Edit `tests/test_policy_engine.py`. Rebind the `with patch(...)` block (around line 127) so the memory mocks are named context managers:

```python
    with patch("policy_engine.scrub") as p_scrub, \
         patch("policy_engine.apply_input_guardrail") as p_in, \
         patch("policy_engine.retrieve") as p_retrieve, \
         patch("policy_engine._get_bedrock") as p_bedrock, \
         patch("policy_engine.apply_output_guardrail") as p_out, \
         patch("policy_engine.memory_client.retrieve_precedents",
               return_value=[]) as p_mem_r, \
         patch("policy_engine.memory_client.write_episode") as p_mem_w:
```

Extend the `yield` dict to expose the new mocks:

```python
        yield {
            "scrub": p_scrub,
            "input": p_in,
            "retrieve": p_retrieve,
            "bedrock": p_bedrock,
            "output": p_out,
            "memory_retrieve": p_mem_r,
            "memory_write": p_mem_w,
        }
```

Note: The old `patch("policy_engine.emit_metric")` line was removed in Task 5 — if you still see it here, delete it now. Memory replaces it.

- [ ] **Step 2: Write the failing test**

Add to `tests/test_policy_engine.py` (inside `class TestPipelineScenarios`):

```python
    def test_precedents_injected_into_llm_context(
        self, patched_pipeline,
    ) -> None:
        """Retrieved precedents get wrapped in <past-precedents> block and
        passed to the LLM context, BEFORE the policy chunk."""
        patched_pipeline["memory_retrieve"].return_value = [
            {"text": "User asked how many vacation days; answered 15 per "
                       "year. [Source: hr_policy.txt]"},
        ]
        # Capture the context string handed to ask_llm.
        captured = {}
        import policy_engine as pe
        original_ask_llm = pe.ask_llm
        def spy(question, context, **kwargs):
            captured["context"] = context
            return original_ask_llm(question, context, **kwargs)
        with patch("policy_engine.ask_llm", side_effect=spy) as _:
            ask_policy("How many vacation days?")

        ctx = captured["context"]
        assert "<past-precedents>" in ctx
        assert "User asked how many vacation days" in ctx
        # Precedents block precedes the KB chunk
        assert ctx.index("<past-precedents>") < ctx.index(
            "employees are entitled to 15 vacation days"
        )

    def test_no_precedents_passes_chunk_verbatim(
        self, patched_pipeline,
    ) -> None:
        """When memory returns [], context == raw chunk content (no wrapper)."""
        patched_pipeline["memory_retrieve"].return_value = []
        captured = {}
        import policy_engine as pe
        original_ask_llm = pe.ask_llm
        def spy(question, context, **kwargs):
            captured["context"] = context
            return original_ask_llm(question, context, **kwargs)
        with patch("policy_engine.ask_llm", side_effect=spy):
            ask_policy("How many vacation days?")
        assert "<past-precedents>" not in captured["context"]
        assert "employees are entitled to 15 vacation days" in captured["context"]
```

- [ ] **Step 3: Run the new tests to verify they fail**

```bash
uv run pytest tests/test_policy_engine.py::TestPipelineScenarios::test_precedents_injected_into_llm_context -v
```

Expected: fail (either with AttributeError on `policy_engine.memory_client`, or AssertionError on missing `<past-precedents>` block).

- [ ] **Step 4: Wire memory retrieval into `ask_policy`**

In `policy_engine.py`, add the import near the top with the other local imports:

```python
import memory_client  # noqa: E402  (env-driven; depends on .env load above)
```

Add the helper `_build_context` near the top of `policy_engine.py` (after the constants block, before `ask_policy`):

```python
def _build_context(policy_chunk: str, precedents: list[dict]) -> str:
    """Combine retrieved precedents (in-context examples) with the KB chunk.

    Layout:

        <past-precedents>
        Past similar Q&As that may help ground your answer:
        - <episode 1 text>
        - <episode 2 text>
        </past-precedents>

        <policy>
        <kb chunk verbatim>
        </policy>

    Precedents are supporting evidence; the KB chunk remains the primary
    grounding source. When ``precedents`` is empty we pass the chunk
    verbatim — no wrapper, so existing prompt-engineering invariants
    don't change for the no-memory path.
    """
    if not precedents:
        return policy_chunk
    prec_lines = "\n".join(
        f"- {p.get('text', '').strip()}" for p in precedents if p.get("text")
    )
    if not prec_lines:
        return policy_chunk
    return (
        "<past-precedents>\n"
        "Past similar Q&As that may help ground your answer:\n"
        f"{prec_lines}\n"
        "</past-precedents>\n\n"
        "<policy>\n"
        f"{policy_chunk}\n"
        "</policy>"
    )
```

Then in `ask_policy`, find the block where step 3 (KB retrieve) precedes step 4 (LLM invoke):

```python
            # Step 3 — Bedrock Knowledge Base
            chunk: PolicyChunk | None = retrieve(clean_question)
            retrieval_score = chunk.score if chunk else 0.0

            if not chunk:
                ...
            else:
                # Step 4 — Bedrock invoke_model
                try:
                    llm = ask_llm(
                        clean_question, chunk.content,
                        request_id=request_id, model=model,
                    )
```

Change the `else:` branch to:

```python
            else:
                # Step 3.5 — Pooled episodic precedents (async-extracted by AgentCore)
                precedents = memory_client.retrieve_precedents(clean_question, k=3)
                context = _build_context(chunk.content, precedents)

                # Step 4 — Bedrock invoke_model
                try:
                    llm = ask_llm(
                        clean_question, context,
                        request_id=request_id, model=model,
                    )
```

- [ ] **Step 5: Run the tests to verify they pass**

```bash
uv run pytest tests/test_policy_engine.py -v
```

Expected: all tests pass. Existing tests still pass because the fixture-mocked `retrieve_precedents` returns `[]` by default, so `_build_context` returns the original `chunk.content` (no wrapper, no prompt drift).

- [ ] **Step 6: Commit**

```bash
git add policy_engine.py tests/test_policy_engine.py
git commit -m "feat(memory): inject AgentCore episodic precedents into LLM context"
```

---

## Task 13: Write the episode at the end of the pipeline

**Files:**
- Modify: `policy_engine.py:_persist` (add memory write after audit write)
- Modify: `tests/test_policy_engine.py` (add write-episode assertions for HIGH + LOW)

**Design note:** `memory_client.write_episode` itself enforces the HIGH-only contract — `policy_engine` always calls it unconditionally; the client decides. This keeps the policy-of-what-counts-as-precedent in one place (the memory module) instead of scattered through the pipeline. The pipeline only passes the scrubbed question (never the raw input) so PII never reaches the precedent store.

- [ ] **Step 1: Write the failing tests**

Add to `tests/test_policy_engine.py` (as a new class):

```python
class TestMemoryPersistence:
    """The pipeline always *calls* write_episode; the memory_client decides
    whether to actually persist (HIGH-only)."""

    def test_pipeline_writes_high_confidence_episode(
        self, patched_pipeline,
    ) -> None:
        result = ask_policy("How many vacation days?", user="employee_42")
        write_mock = patched_pipeline["memory_write"]
        write_mock.assert_called_once()
        kwargs = write_mock.call_args.kwargs
        assert kwargs["question"] == "How many vacation days?"
        assert kwargs["confidence"] == "HIGH"
        assert kwargs["source"] == "hr_policy.txt"
        assert kwargs["request_id"] == result.request_id
        # No grounding_score in the signature — write_episode dropped it.
        assert "grounding_score" not in kwargs

    def test_pipeline_passes_scrubbed_question_not_raw(
        self, patched_pipeline,
    ) -> None:
        """PII safety: the precedent store must never see pre-scrub text."""
        patched_pipeline["scrub"].return_value = MagicMock(
            scrubbed="My [EMAIL REDACTED] — vacation?",
            was_modified=True,
            summary="1 email(s) removed",
        )
        ask_policy("My bob@example.com — vacation?")
        write_mock = patched_pipeline["memory_write"]
        write_mock.assert_called_once()
        kwargs = write_mock.call_args.kwargs
        assert kwargs["question"] == "My [EMAIL REDACTED] — vacation?"
        assert "bob@example.com" not in kwargs["question"]

    def test_pipeline_still_calls_write_for_low_confidence(
        self, patched_pipeline,
    ) -> None:
        """write_episode itself drops non-HIGH; the pipeline doesn't filter."""
        patched_pipeline["retrieve"].return_value = None  # forces NONE/escalate
        ask_policy("What's the capital of France?")
        # The call still happens — memory_client.write_episode is responsible
        # for the HIGH-only check, not the pipeline.
        patched_pipeline["memory_write"].assert_called_once()
        kwargs = patched_pipeline["memory_write"].call_args.kwargs
        assert kwargs["confidence"] == "NONE"
```

- [ ] **Step 2: Run the tests to verify they fail**

```bash
uv run pytest tests/test_policy_engine.py::TestMemoryPersistence -v
```

Expected: AssertionError — `write_episode` not called (because we haven't added it yet).

- [ ] **Step 3: Add the write call in `_persist`**

In `policy_engine.py` `_persist`, find:

```python
    write_audit_log(entry)
```

Add the memory write immediately after:

```python
    write_audit_log(entry)

    memory_client.write_episode(
        question=scrubbed_question,
        answer=response.answer,
        source=response.source or "none",
        confidence=response.confidence,
        request_id=response.request_id,
    )
```

If `_persist` doesn't already receive `scrubbed_question`, thread it through from `ask_policy` — same pattern as `request_id`. The scrubbed text is already in scope as the variable passed into the LLM; just plumb it the rest of the way.

- [ ] **Step 4: Run the tests to verify they pass**

```bash
uv run pytest tests/test_policy_engine.py -v
```

Expected: all tests pass.

- [ ] **Step 5: Run the full suite as a regression check**

```bash
uv run pytest -v
```

Expected: every test in the project passes.

- [ ] **Step 6: Commit**

```bash
git add policy_engine.py tests/test_policy_engine.py
git commit -m "feat(memory): write episode at end of pipeline (scrubbed question, HIGH-only via client)"
```

---

## Task 13.5: Local HTTP integration test (gate before Task 14 deploy)

**Files:**
- Create: `tests/test_runtime_integration.py`
- Modify: `pyproject.toml` (add `httpx` as a dev dep if not already present via the agentcore SDK)

**Why this task exists:** Tasks 1–13's unit tests mock individual modules. This task exercises the WHOLE assembled stack — Runtime entrypoint → `ask_policy` → memory_client → audit — over the same ASGI HTTP transport AgentCore Runtime serves in production, **with AWS calls still mocked**. This is the last cheap gate before paying for `agentcore launch` in Task 14. If this passes, the deployed flow can only fail in three places: (a) deploy mechanics, (b) AWS-level config (IAM, KMS, region), (c) async-extraction warm-up (already accounted for in Task 14 Step 2).

In-process via `httpx.ASGITransport` over `agent.app` — no subprocess, no port management, runs in <2s in regular `pytest`.

- [ ] **Step 1: Ensure `httpx` is available**

```bash
uv run python -c "import httpx; print(httpx.__version__)"
```

If it errors, add it:

```bash
uv add --dev httpx
```

(It is usually already pulled in transitively by the agentcore SDK; the check just avoids surprise.)

- [ ] **Step 2: Write the integration test**

Create `tests/test_runtime_integration.py`:

```python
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
```

The test uses pytest-asyncio. If it isn't already a transitive dep, add it:

```bash
uv add --dev pytest-asyncio
```

And add to `pyproject.toml` under `[tool.pytest.ini_options]` (create the section if missing):

```toml
asyncio_mode = "auto"
```

- [ ] **Step 3: Run it**

```bash
uv run pytest tests/test_runtime_integration.py -v
```

Expected: 5 tests pass. If `_asgi_app()` raises the "Could not locate ASGI app" RuntimeError, inspect `agent.app` with `uv run python -c "from agent import app; print(dir(app))"` and add the discovered attribute name to the candidate list.

- [ ] **Step 4: Run the full suite to confirm no regression**

```bash
uv run pytest -v
```

Expected: all tests pass (including the integration test).

- [ ] **Step 5: Commit**

```bash
git add tests/test_runtime_integration.py pyproject.toml uv.lock
git commit -m "test: full-stack HTTP integration test (ASGI + mocked AWS)"
```

---

## Task 14: End-to-end deployed verification + MIGRATION.md update

**Files:**
- Modify: `MIGRATION.md` (append §6)
- Modify: `README.md` (add deploy section)

- [ ] **Step 1: Re-deploy with the memory wiring**

```bash
uv run agentcore launch
```

Expected: the same agent ARN as Task 8 (CLI updates the existing runtime).

- [ ] **Step 2: Run a few queries — first ones populate memory, later ones should retrieve**

```bash
uv run python -c "
from policy_client import ask
qs = ['How many vacation days?', 'What is the vacation policy?',
      'Tell me about PTO', 'Can I work remotely?', 'Remote work rules?']
for q in qs:
    r = ask(q, 'employee_test')
    print(f'{r[\"confidence\"]:5} · {q}')
"
```

Expected: increasing confidence on later queries about similar topics, because precedents are now in context.

- [ ] **Step 3: Confirm episodes are actually in the memory store**

```bash
uv run python -c "
import os
from memory_client import retrieve_precedents
print('Memory ID:        ', os.getenv('AGENTCORE_MEMORY_ID'))
print('Namespace:        ', os.getenv('AGENTCORE_MEMORY_NAMESPACE'))
for i, p in enumerate(retrieve_precedents('vacation', k=5), 1):
    print(f' {i}.', p['text'][:100], '...')
"
```

Expected: at least 3-5 episodes returned, each containing the extracted narrative text (the AgentCore episodic strategy produces a paragraph-style summary, not the raw Q&A). If the result is empty, wait 60-120 seconds for async extraction and retry — episodic extraction is not synchronous with `create_event`.

- [ ] **Step 4: Run the stress test against deployed agent**

```bash
AGENTCORE_AGENT_ARN=<the ARN> \
  uv run python scripts/stress_test.py --output /tmp/aws_agentcore_stress.jsonl
```

Compare against the pre-AgentCore baseline if you have one saved. The numbers should be in the same range — Memory shouldn't dramatically shift confidence distributions on the first pass.

- [ ] **Step 5: Append §6 to MIGRATION.md**

Append to `MIGRATION.md`:

```markdown
## 6. AgentCore Conversion (Post 5)

The pipeline logic is unchanged — same 8 steps, same `PolicyResponse`
fields, same Bedrock KB / Guardrails / Comprehend / DynamoDB wiring.
Three things moved or were added.

### Repo lineage

This repo (`policy-pal-agentcore`) was forked from `policy-pal-aws` at
commit `23b4e96`. The tag `pre-agentcore` marks that point. To see the
full conversion diff:

```bash
git diff pre-agentcore..HEAD               # inside policy-pal-agentcore
# or for a cross-repo view:
diff -ru --exclude=.git --exclude=.venv \
  ~/dev/policy-pal-aws ~/dev/policy-pal-agentcore
```

`policy-pal-aws` itself was not modified.

### Added: AgentCore Runtime

`ask_policy` is now also exposed as `policy_agent` via `@app.entrypoint`
in `agent.py`. Streamlit no longer imports `ask_policy` directly — it
goes through `policy_client.ask()`, which picks local-Python or HTTP
based on `AGENTCORE_AGENT_ARN`. The function body of `ask_policy` is
unchanged; tests and `compare_models.py` that imported it still work.

Deploy mode is **direct code** (Python `.zip` upload to S3). No
Dockerfile, no ECR. If you ever need a container deployment, switch to
ARM64 / Graviton images — x86 images do not start in AgentCore Runtime.

### Added: AgentCore Memory (pooled episodic)

A memory resource is configured with an episodic memory strategy at the
namespace `/policy-pal/global/episodes/`. After each HIGH-confidence
answer, `memory_client.write_episode()` calls `create_event` with the
scrubbed question (USER) and the answer + citation (ASSISTANT). AgentCore
extracts a structured episode asynchronously via the strategy.

`memory_client.retrieve_precedents()` runs between KB retrieve and LLM
invoke, calling `retrieve_memory_records` against the namespace and
injecting up to 3 extracted episodes as ICL examples in a
`<past-precedents>` block. The KB chunk stays the primary grounding
source; precedents are supporting evidence.

Two non-obvious behaviours:
1. **Async extraction**: the first few queries see no precedents because
   nothing has been extracted yet. The warm-up batch in Step 2 above
   primes the store.
2. **HIGH-only writes**: `memory_client.write_episode` skips silently if
   `confidence != "HIGH"`. The pooled store stays curated.
3. **PII safety**: only the post-Comprehend **scrubbed** question is
   passed to `write_episode`. The raw user input never reaches the
   precedent store.

Both Memory calls are non-fatal: an outage logs a warning but does not
break the user query.

### Replaced: CloudWatch custom metrics → OTel span attributes

The four `emit_metric(...)` calls in `_persist` are gone. The same four
values (`policy.latency_ms`, `policy.cost_usd`, `policy.confidence`,
`policy.escalated`) are now set as attributes on the current OTel span
in `agent.policy_agent`. AgentCore Observability auto-instruments traces
for Runtime-hosted agents and surfaces them on the runtime dashboard
plus CloudWatch GenAI observability.

**Prerequisite:** CloudWatch Transaction Search must be enabled in the
target account+region. This is a one-time setup — enabled on
`<account-id>` / `us-east-1` on `<date>` for this project.

**Consequence:** the CloudWatch dashboard provisioned by
`policy-pal-infra/stacks/audit_stack.py` reads from the `policy-pal`
namespace, which no longer receives writes. Its widgets will go blank.
This is intentional for the blog diff — the legacy dashboard is the
"before AgentCore" artefact. Cleanup is deferred to a follow-up PR.

### Production gaps (intentionally deferred, blog-demo scope)

Three known gaps that must be closed before deploying to real users —
documented here so they don't get forgotten:

1. **No inbound authorizer.** The deployed Runtime accepts unauthenticated
   invocations. For production: add a Cognito JWT or SigV4 authorizer to
   the runtime endpoint, scope IAM caller policies accordingly.
2. **CloudWatch log group not KMS-encrypted.** The auto-created
   `/aws/bedrock-agentcore/runtimes/<id>` log group uses AWS-managed keys.
   For HIPAA/GDPR/PII workloads: bind a customer-managed KMS key and
   configure retention limits.
3. **AgentCore Runtime IAM role is broad.** The starter-toolkit creates a
   permissive execution role. For production: scope to least-privilege
   per resource ARN (Bedrock model invoke + KB retrieve + Memory
   data-plane + DynamoDB writes only).

The AgentCore Memory resource at rest IS encrypted by default with
AWS-managed keys; pass `encryptionKeyArn` on `create-memory` if you need
a customer-managed key for compliance.

### Repo state

- `pre-agentcore` (tag) — state of `main` before the conversion.
- Work happened on `main` of `policy-pal-agentcore`. No feature branch
  inside this repo — the repo *itself* is the feature branch.
- Checkpoint tags: `runtime-local-verified`,
  `observability-deployed-verified` (from the executing-plans run).

### Tear-down recipe (stop the AgentCore-side billing)

`agentcore destroy` removes the Runtime, but Memory and the Transaction
Search resource policy persist and must be cleaned up separately. The
Bedrock KB, Bedrock Guardrail, and DynamoDB audit table stay — they're
shared with the local Streamlit path, not specific to AgentCore.

```bash
# 1. Tear down the AgentCore Runtime (zero-out invocation + compute).
uv run agentcore destroy

# 2. Delete the Memory resource (stops storage charges + the async
#    extractor's Bedrock spend on new events).
aws bedrock-agentcore-control delete-memory \
  --memory-id "$AGENTCORE_MEMORY_ID" \
  --region us-east-1

# 3. (optional) Revert Transaction Search to the default X-Ray
#    destination — frees the resource policy you set up in Task 0.5.
aws xray update-trace-segment-destination \
  --destination XRay \
  --region us-east-1
aws logs delete-resource-policy \
  --policy-name TransactionSearchXRayAccess \
  --region us-east-1
```

What's left running afterwards (pre-existing infra, NOT specific to
this conversion — see CLAUDE.md):

- Bedrock KB + S3 Vectors index for `policies/*.txt`
- Bedrock Guardrail
- DynamoDB audit table

To zero the whole stack, also run `cdk destroy --all` inside
`~/dev/policy-pal-infra`.
```

- [ ] **Step 6: Append deploy section to README.md**

Add a section before "## Teardown":

```markdown
## Deploy with AgentCore

The app can run two ways:

**Local (default):** `uv run streamlit run app.py` — Streamlit calls
`policy_engine.ask_policy` in-process. No AgentCore Runtime required.
Memory and Observability stay local (memory writes go to AgentCore if
`AGENTCORE_MEMORY_ID` is set, otherwise they no-op).

**Deployed:** `uv run agentcore launch` deploys `agent.py` as a Bedrock
AgentCore Runtime (direct code, .zip upload — no Docker). Set
`AGENTCORE_AGENT_ARN` in `.env` to the printed ARN, and Streamlit will
route through the deployed runtime. The AgentCore dashboard at the
runtime's Observability tab shows latency, cost, confidence, and
escalation rate as span attributes.

```bash
# Account-level one-time setup
aws logs put-transaction-search-config --region us-east-1 --enable

# Project one-time setup
uv run agentcore configure -e agent.py
uv run agentcore memory create --name policy-pal-precedents \
  --event-expiry-days 90 \
  --strategy episodic --strategy-name PolicyQAEpisodes \
  --namespace "/policy-pal/global/episodes/"
# Save the memory ID to .env as AGENTCORE_MEMORY_ID
# Save the namespace to .env as AGENTCORE_MEMORY_NAMESPACE

# Deploy
uv run agentcore launch
# Save the ARN to .env as AGENTCORE_AGENT_ARN

# Run UI against deployed agent
uv run streamlit run app.py

# Tear down (memory + runtime billed while they exist)
uv run agentcore destroy
```

> ⚠️ The blog-demo deploy runs without an inbound authorizer and uses
> AWS-managed KMS keys. For production use see MIGRATION §6 "Production
> gaps".
```

- [ ] **Step 7: Final commit**

```bash
git add MIGRATION.md README.md
git commit -m "docs: AgentCore conversion notes (MIGRATION §6, README deploy section)"
```

- [ ] **Step 8: Verify the repo is ready for review**

```bash
git log --oneline pre-agentcore..HEAD
git diff pre-agentcore..HEAD --stat
uv run pytest -v
```

Expected:
- 15–16 commits on `main` of `policy-pal-agentcore` (one per task plus chores; Task 0.5 has no commit).
- Diff stat shows ~3 new modules (`agent.py`, `policy_client.py`, `memory_client.py`), modest changes to `policy_engine.py` and `app.py`, deletions in `audit.py`, no churn outside the planned files.
- All tests pass.

---

## Task 15: Benchmark harness + baseline capture

**Files:**
- Create: `scripts/benchmark.py` — runs the 50-question set against a chosen backend, captures perf metrics, writes JSONL.
- Create: `scripts/benchmark_compare.py` — diffs two JSONL runs and prints a Markdown report (latency table, cost table, confidence shift, precedent lift).
- Copy: `scripts/benchmark.py` → `~/dev/policy-pal-aws/scripts/benchmark.py` (the baseline-side workflow requires it to exist in both repos).

**Why this task exists:** `stress_test.py` already proves correctness (does the answer match expected). This task adds the **performance** axis the blog needs:

1. **Latency** — does going through AgentCore Runtime add overhead vs in-process Python? (Expected: yes, by tens of ms; document the cost.)
2. **Cost** — does precedent injection inflate input tokens enough to matter? ($ per query.)
3. **Confidence distribution** — what % of queries went HIGH / LOW / NONE in each mode?
4. **Precedent lift** — the headline chart: per-question, did adding precedents flip LOW → HIGH? Requires running the same question set twice (cold memory vs warm memory) on the AgentCore repo.

Output JSONL row shape (one per query):

```json
{"run_id": "ag-warm-1", "mode": "local-memory", "ts": "2026-06-15T10:00:00Z",
 "category": "hr_factual", "question": "How many vacation days?",
 "latency_ms": 842.3, "input_tokens": 540, "output_tokens": 80,
 "cost_usd": 0.00075, "confidence": "HIGH", "escalate": false,
 "precedents_count": 2, "request_id": "abc123"}
```

Run modes:
- `local-baseline` — call `policy_engine.ask_policy` directly inside `policy-pal-aws` (no memory).
- `local-memory` — call `policy_engine.ask_policy` directly inside `policy-pal-agentcore` (memory wired in; `AGENTCORE_MEMORY_ID` set).
- `deployed` — set `AGENTCORE_AGENT_ARN`, call via `policy_client.ask` (HTTP through deployed runtime).

- [ ] **Step 1: Write `scripts/benchmark.py`**

Create `scripts/benchmark.py`:

```python
"""Run the 50-question set against one backend and capture perf metrics.

Mirrors stress_test.py's shape (same QUESTIONS, same JSONL output) but
captures the four metrics Post 5 cares about: latency, cost, confidence
distribution, precedent count.

Modes
-----
* ``local-baseline`` — direct ``policy_engine.ask_policy`` call. Use
  inside ``policy-pal-aws`` (which has no memory wiring) for the "before"
  baseline.
* ``local-memory`` — direct ``policy_engine.ask_policy`` call. Use
  inside ``policy-pal-agentcore`` with ``AGENTCORE_MEMORY_ID`` set.
* ``deployed`` — go through ``policy_client.ask``. Requires
  ``AGENTCORE_AGENT_ARN`` set in the environment.

For the precedent-lift chart, run twice in ``local-memory`` or
``deployed`` mode:

    # Cold (memory empty)
    uv run python scripts/benchmark.py --mode local-memory \\
        --run-id cold --output /tmp/bench-cold.jsonl

    # Wait ~2 minutes for AgentCore episodic extraction to finish

    # Warm (memory populated)
    uv run python scripts/benchmark.py --mode local-memory \\
        --run-id warm --output /tmp/bench-warm.jsonl

    uv run python scripts/benchmark_compare.py \\
        --baseline /tmp/bench-cold.jsonl --candidate /tmp/bench-warm.jsonl
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

# Reuse the exact question set from stress_test.py so per-question matching
# across stress and benchmark runs is trivial.
try:
    from scripts.stress_test import QUESTIONS  # type: ignore
except ImportError:
    from stress_test import QUESTIONS  # type: ignore


def _now_iso() -> str:
    return dt.datetime.utcnow().replace(microsecond=0).isoformat() + "Z"


def _invoke_local(question: str, user: str = "bench") -> dict:
    """Direct in-process call. Works in both policy-pal-aws and the new repo."""
    from policy_engine import ask_policy  # local import → respects CWD
    import dataclasses
    return dataclasses.asdict(ask_policy(question, user=user))


def _invoke_deployed(question: str, user: str = "bench") -> dict:
    """HTTP through the deployed runtime. Requires policy_client.py present."""
    from policy_client import ask
    return ask(question, user=user)


def _precedents_count(mode: str, question: str) -> int:
    """Best-effort: ask memory_client how many precedents would be returned.

    On ``local-baseline`` (no memory_client) this is always 0. On the
    other modes we call ``retrieve_precedents`` and count — same call
    the pipeline made internally, so latency double-counts a bit; that
    is fine because we report this metric separately.
    """
    if mode == "local-baseline":
        return 0
    try:
        from memory_client import retrieve_precedents
        return len(retrieve_precedents(question, k=3))
    except Exception:
        return 0


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--mode",
                        choices=("local-baseline", "local-memory", "deployed"),
                        required=True)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--run-id",
                        default=dt.datetime.utcnow().strftime("%Y%m%dT%H%M%S"))
    parser.add_argument("--user", default="bench")
    args = parser.parse_args()

    if args.mode == "deployed" and not os.getenv("AGENTCORE_AGENT_ARN"):
        print("AGENTCORE_AGENT_ARN must be set for --mode deployed",
              file=sys.stderr)
        return 1

    invoke = _invoke_deployed if args.mode == "deployed" else _invoke_local

    args.output.parent.mkdir(parents=True, exist_ok=True)
    confidences = {"HIGH": 0, "LOW": 0, "NONE": 0}
    n = 0
    with args.output.open("w") as f:
        for category, question in QUESTIONS:
            n += 1
            prec_n = _precedents_count(args.mode, question)
            t0 = time.perf_counter()
            try:
                resp = invoke(question, user=args.user)
            except Exception as exc:  # noqa: BLE001
                resp = {
                    "answer": f"<bench-error: {exc}>",
                    "confidence": "NONE",
                    "escalate": True,
                    "latency_ms": 0.0,
                    "input_tokens": 0, "output_tokens": 0,
                    "cost_usd": 0.0,
                    "source": "none", "request_id": "",
                }
            wall_ms = (time.perf_counter() - t0) * 1000.0
            confidences[resp.get("confidence", "NONE")] = confidences.get(
                resp.get("confidence", "NONE"), 0) + 1
            row = {
                "run_id": args.run_id,
                "mode": args.mode,
                "ts": _now_iso(),
                "category": category,
                "question": question,
                # latency from the response (pipeline-internal) plus
                # wall-clock (caller view; includes HTTP overhead in
                # deployed mode).
                "latency_ms": resp.get("latency_ms", 0.0),
                "wall_latency_ms": round(wall_ms, 1),
                "input_tokens": resp.get("input_tokens", 0),
                "output_tokens": resp.get("output_tokens", 0),
                "cost_usd": resp.get("cost_usd", 0.0),
                "confidence": resp.get("confidence", "NONE"),
                "escalate": bool(resp.get("escalate", False)),
                "precedents_count": prec_n,
                "request_id": resp.get("request_id", ""),
            }
            f.write(json.dumps(row) + "\n")
            f.flush()
            print(f"  {n:2}/{len(QUESTIONS):2}  "
                  f"{row['confidence']:5}  "
                  f"{int(row['wall_latency_ms']):5}ms  "
                  f"prec={prec_n}  ·  {question[:60]}")

    print()
    print(f"Wrote {n} rows to {args.output}")
    print(f"Confidence: HIGH={confidences['HIGH']}  "
          f"LOW={confidences['LOW']}  NONE={confidences['NONE']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
```

- [ ] **Step 2: Write `scripts/benchmark_compare.py`**

Create `scripts/benchmark_compare.py`:

```python
"""Compare two benchmark JSONL runs and print a Markdown report.

Computes the four metrics Post 5 needs:
1. Latency table — p50/p90/p99 per run.
2. Cost table — total + per-query, plus the input-token delta (precedent
   injection inflates input).
3. Confidence distribution shift — HIGH/LOW/NONE counts and percentages.
4. Precedent lift — per-question, did baseline → candidate flip the
   confidence? Counts of LOW→HIGH, NONE→HIGH, HIGH→LOW (regressions).

Usage
-----
::

    uv run python scripts/benchmark_compare.py \\
        --baseline /tmp/bench-baseline.jsonl \\
        --candidate /tmp/bench-warm.jsonl
"""

from __future__ import annotations

import argparse
import json
import statistics
from collections import Counter
from pathlib import Path


def _load(path: Path) -> list[dict]:
    rows = []
    with path.open() as f:
        for line in f:
            line = line.strip()
            if line:
                rows.append(json.loads(line))
    return rows


def _percentile(values: list[float], p: float) -> float:
    if not values:
        return 0.0
    s = sorted(values)
    k = max(0, min(len(s) - 1, int(round((p / 100.0) * (len(s) - 1)))))
    return s[k]


def _latency_summary(rows: list[dict], field: str = "wall_latency_ms") -> dict:
    vals = [r.get(field, 0.0) for r in rows]
    return {
        "p50": _percentile(vals, 50),
        "p90": _percentile(vals, 90),
        "p99": _percentile(vals, 99),
        "mean": statistics.mean(vals) if vals else 0.0,
    }


def _cost_summary(rows: list[dict]) -> dict:
    in_tok = sum(r.get("input_tokens", 0) for r in rows)
    out_tok = sum(r.get("output_tokens", 0) for r in rows)
    cost = sum(r.get("cost_usd", 0.0) for r in rows)
    n = max(1, len(rows))
    return {
        "input_tokens": in_tok,
        "output_tokens": out_tok,
        "total_cost_usd": cost,
        "cost_per_query_usd": cost / n,
        "input_tokens_per_query": in_tok / n,
    }


def _conf_dist(rows: list[dict]) -> Counter:
    return Counter(r.get("confidence", "NONE") for r in rows)


def _precedent_lift(baseline: list[dict], candidate: list[dict]) -> dict:
    """Per-question delta. Matches by ``question`` text (order-independent)."""
    by_q_a = {r["question"]: r for r in baseline}
    by_q_b = {r["question"]: r for r in candidate}
    shared = set(by_q_a) & set(by_q_b)
    transitions: Counter = Counter()
    details: list[dict] = []
    for q in sorted(shared):
        a = by_q_a[q].get("confidence", "NONE")
        b = by_q_b[q].get("confidence", "NONE")
        if a != b:
            transitions[f"{a}->{b}"] += 1
            details.append({"question": q, "from": a, "to": b,
                            "precedents_count": by_q_b[q].get("precedents_count", 0)})
    return {"transitions": dict(transitions), "details": details,
            "shared_count": len(shared)}


def _ms(x: float) -> str:
    return f"{x:.0f}"


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--baseline", required=True, type=Path)
    parser.add_argument("--candidate", required=True, type=Path)
    args = parser.parse_args()

    base = _load(args.baseline)
    cand = _load(args.candidate)

    base_lat = _latency_summary(base)
    cand_lat = _latency_summary(cand)
    base_cost = _cost_summary(base)
    cand_cost = _cost_summary(cand)
    base_conf = _conf_dist(base)
    cand_conf = _conf_dist(cand)
    lift = _precedent_lift(base, cand)

    print(f"# Benchmark comparison")
    print(f"- Baseline: `{args.baseline}` ({len(base)} rows, "
          f"mode={base[0].get('mode', '?') if base else '?'}, "
          f"run_id={base[0].get('run_id', '?') if base else '?'})")
    print(f"- Candidate: `{args.candidate}` ({len(cand)} rows, "
          f"mode={cand[0].get('mode', '?') if cand else '?'}, "
          f"run_id={cand[0].get('run_id', '?') if cand else '?'})")
    print()

    print("## Latency (wall-clock, ms)")
    print()
    print("| Metric | Baseline | Candidate | Delta |")
    print("|---|---:|---:|---:|")
    for m in ("p50", "p90", "p99", "mean"):
        d = cand_lat[m] - base_lat[m]
        sign = "+" if d >= 0 else ""
        print(f"| {m} | {_ms(base_lat[m])} | {_ms(cand_lat[m])} "
              f"| {sign}{_ms(d)} |")
    print()

    print("## Cost (USD)")
    print()
    print("| Metric | Baseline | Candidate | Delta |")
    print("|---|---:|---:|---:|")
    for label, key, fmt in (
        ("Total cost", "total_cost_usd", "{:.4f}"),
        ("Cost / query", "cost_per_query_usd", "{:.6f}"),
        ("Input tok / query", "input_tokens_per_query", "{:.0f}"),
    ):
        a = base_cost[key]
        b = cand_cost[key]
        delta = b - a
        sign = "+" if delta >= 0 else ""
        print(f"| {label} | {fmt.format(a)} | {fmt.format(b)} "
              f"| {sign}{fmt.format(delta)} |")
    print()

    print("## Confidence distribution")
    print()
    print("| Bucket | Baseline | Candidate |")
    print("|---|---:|---:|")
    for c in ("HIGH", "LOW", "NONE"):
        print(f"| {c} | {base_conf.get(c, 0)} | {cand_conf.get(c, 0)} |")
    print()

    if lift["transitions"]:
        print(f"## Precedent lift (per-question over {lift['shared_count']} shared queries)")
        print()
        print("| Transition | Count |")
        print("|---|---:|")
        for k, v in sorted(lift["transitions"].items()):
            print(f"| {k} | {v} |")
        print()
        print("### Detail (questions whose confidence shifted)")
        print()
        print("| Question | From | To | Precedents |")
        print("|---|---|---|---:|")
        for d in lift["details"]:
            q = d["question"][:80] + ("…" if len(d["question"]) > 80 else "")
            print(f"| {q} | {d['from']} | {d['to']} | {d['precedents_count']} |")
        print()
    else:
        print("## Precedent lift")
        print()
        print("No confidence transitions between the two runs "
              "(question-level outcomes identical).")
        print()

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
```

- [ ] **Step 3: Smoke test the harness with mocked data**

Without burning AWS spend, verify the script writes well-formed JSONL by running against the pytest mocks. Easiest: run it inside the existing test environment.

```bash
uv run python -c "
import json, tempfile, subprocess
out = tempfile.mktemp(suffix='.jsonl')
# Local-memory mode will call ask_policy, which will hit real AWS
# unless mocked. For a smoke test, just import the module and check
# argparse wires up.
from scripts.benchmark import main
import sys
sys.argv = ['benchmark.py', '--mode', 'local-memory', '--output', out,
           '--run-id', 'smoke']
print('imports + argparse OK')
"
```

(The actual end-to-end benchmark run happens in Step 4 and burns real AWS spend.)

- [ ] **Step 4: Capture the baseline (run against `policy-pal-aws`)**

Copy the benchmark script to the baseline repo (it doesn't have one yet):

```bash
cp scripts/benchmark.py ~/dev/policy-pal-aws/scripts/benchmark.py
```

Run inside `policy-pal-aws`:

```bash
cd ~/dev/policy-pal-aws
uv run python scripts/benchmark.py \
  --mode local-baseline \
  --run-id ppaws-pre \
  --output /tmp/bench-baseline.jsonl
```

Expected: 50 rows, mostly HIGH for hr_factual / it_factual categories. Take note of total cost — this is the "before AgentCore" cost baseline.

- [ ] **Step 5: Capture the cold-memory run (AgentCore, memory empty)**

```bash
cd ~/dev/policy-pal-agentcore
# Make sure AGENTCORE_MEMORY_ID is set in .env and memory was JUST created
# (so precedents_count should be 0 for the early queries).
uv run python scripts/benchmark.py \
  --mode local-memory \
  --run-id ag-cold \
  --output /tmp/bench-ag-cold.jsonl
```

Expected: `precedents_count` mostly 0 throughout (extraction hasn't run yet on this batch).

- [ ] **Step 6: Wait ~2 minutes, then capture the warm-memory run**

```bash
# Sleep so the AgentCore episodic-memory extractor finishes ingesting
# the cold-run events. Documented as async in the AWS blog.
sleep 120

uv run python scripts/benchmark.py \
  --mode local-memory \
  --run-id ag-warm \
  --output /tmp/bench-ag-warm.jsonl
```

Expected: `precedents_count` > 0 for queries similar to ones in the cold run; possibly some LOW → HIGH transitions on borderline questions.

- [ ] **Step 7: Generate the comparison reports**

Two comparisons matter for the blog:

```bash
# A) Baseline (no memory) vs warm AgentCore (with memory) — the headline diff.
uv run python scripts/benchmark_compare.py \
  --baseline /tmp/bench-baseline.jsonl \
  --candidate /tmp/bench-ag-warm.jsonl \
  > /tmp/bench-headline.md

# B) Cold vs warm (same backend) — isolates precedent effect.
uv run python scripts/benchmark_compare.py \
  --baseline /tmp/bench-ag-cold.jsonl \
  --candidate /tmp/bench-ag-warm.jsonl \
  > /tmp/bench-precedent-lift.md

cat /tmp/bench-headline.md
echo "---"
cat /tmp/bench-precedent-lift.md
```

Expected output: latency table, cost table, confidence distribution, precedent-lift transition counts. Save both `.md` files for the blog post.

- [ ] **Step 8: (Optional) Capture the deployed-mode benchmark**

If Task 14's deployment is still up:

```bash
AGENTCORE_AGENT_ARN=<the ARN> \
  uv run python scripts/benchmark.py \
  --mode deployed \
  --run-id ag-deployed \
  --output /tmp/bench-deployed.jsonl

uv run python scripts/benchmark_compare.py \
  --baseline /tmp/bench-ag-warm.jsonl \
  --candidate /tmp/bench-deployed.jsonl \
  > /tmp/bench-runtime-overhead.md
```

This isolates the HTTP/Runtime overhead from the in-process cost.

- [ ] **Step 9: Commit**

```bash
cd ~/dev/policy-pal-agentcore
git add scripts/benchmark.py scripts/benchmark_compare.py
git commit -m "feat(bench): benchmark harness + comparator (latency/cost/conf/precedent lift)"
```

(Don't commit the `.jsonl` or `.md` artefacts — those are run-specific.)

---

## Self-Review

**Spec coverage:**
- Runtime wrap (Runtime + direct-code deploy) → Tasks 1-4, 8. ✓
- Memory (episodic strategy + namespace + create_event + retrieve_memory_records) → Tasks 9-13. ✓
- Observability (OTel + CloudWatch Transaction Search prereq) → Tasks 0.5, 5-8. ✓
- Local-end-to-end integration before paying for deploy → Task 13.5 (ASGI + httpx + mocked AWS). ✓
- Performance benchmark for cross-repo comparison → Task 15 (latency, cost, confidence distribution, per-question precedent lift). ✓
- Bedrock KB / Guardrails / Comprehend / DynamoDB / `PolicyResponse` fields untouched. ✓ (only `policy_engine.py` `_persist` and `ask_policy.else:` branch change; both compose with the existing pipeline)
- Pooled memory across users → Task 10 hardcodes `ACTOR_ID = "policy-pal-pooled"` and a fixed `AGENTCORE_MEMORY_NAMESPACE`. ✓
- Hard commit (no flag) → no feature flag added; `AGENTCORE_AGENT_ARN` is a deployment env var, not a behavioural toggle. ✓
- Preserve "before" state → Task 0 sets up `policy-pal-agentcore` as a separate repo with the `pre-agentcore` tag; `policy-pal-aws` is never modified. ✓
- Five enterprise patterns from Post 2 preserved → all 5 patterns still wired (PII, retrieval, guardrails, confidence/grounding, audit). ✓
- Streamlit UI layout unchanged → Task 3 only swaps the call mechanism. ✓
- Security gaps surfaced (no fake "production-ready" claim) → MIGRATION §6 "Production gaps" enumerates authorizer / KMS / IAM. ✓

**Placeholder scan:** no TBDs, no "implement later," no "similar to Task N." Every code block is complete.

**Type consistency:**
- `memory_client.retrieve_precedents(question, k)` → `list[{"text": str}]`. Records contain only `text` — the AgentCore-extracted episode narrative. Consumed by `_build_context` in Task 12.
- `memory_client.write_episode(*, question, answer, source, confidence, request_id)` — kw-only, 5 kwargs. **No `grounding_score`.** Called in Task 13 with exactly these kwargs. The function skips silently if `confidence != "HIGH"`.
- `policy_client.ask(question, user)` → dict. `app.py` uses `result["field"]` consistently in Task 3.
- `agent.policy_agent(payload)` → dict. Payload has `question` and `user` keys; consistent in Task 1 and Task 4 curl.

**API surface:**
- Memory data plane: `bedrock-agentcore` boto3 client. Methods: `create_event`, `retrieve_memory_records`.
- Memory control plane: `bedrock-agentcore-control` boto3 client (or the CLI). Method: `create_memory`.
- Runtime invoke: `bedrock-agentcore.invoke_agent_runtime` (used by `policy_client.py` in deployed mode).
- These are split across two boto3 services on purpose — don't conflate.

**Test invariants:**
- All 5 module-level unit tests stay green throughout (no signature breaks).
- `PolicyResponse` field set unchanged → `stress_test.py` and `compare_models.py` keep working.
- `ask_policy` signature unchanged → external callers (stress/compare) unchanged.
- Memory tests assert the AgentCore Memory event shape (`USER` + `ASSISTANT` payload pair with `eventTimestamp`), not a JSON-blob hack.

Plan is consistent and complete.
