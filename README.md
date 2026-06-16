# policy-pal-aws

The **AWS-native** variant of [`policy-pal`](https://github.com/lightshadow1/policy-pal)
— same five enterprise LLM patterns, same pipeline, same dataclasses, but
every "production AWS" column is wired up.

| Pattern | This repo | Was (in `policy-pal`) |
|---|---|---|
| PII scrubbing | Amazon Comprehend | regex |
| Retrieval | Bedrock Knowledge Base + S3 Vectors | keyword overlap |
| Guardrails | Bedrock Guardrails | local regex / scoring |
| Audit log | DynamoDB + CloudWatch | CSV file |

If you want the local "no cloud, just regex and the Anthropic SDK"
starting point, read [`policy-pal`](https://github.com/lightshadow1/policy-pal)
first — this repo assumes you have already.

## Repos in this series

- **[`policy-pal`](https://github.com/lightshadow1/policy-pal)** — local
  starting point; runs on a laptop with an Anthropic API key.
- **[`policy-pal-infra`](../policy-pal-infra)** — AWS CDK that provisions
  the four backends this app talks to.
- **`policy-pal-aws`** — *(this repo)* the application that consumes them.

## Project structure

```
policy-pal-aws/
├── policies/                 # raw .txt files; uploaded to S3 by infra repo
│   ├── hr_policy.txt
│   └── it_policy.txt
├── pii_scrubber.py           # Amazon Comprehend
├── retriever.py              # Bedrock Knowledge Base
├── guardrails.py             # Bedrock Guardrails (+ local grounding score)
├── audit.py                  # DynamoDB + CloudWatch
├── policy_engine.py          # 8-step pipeline orchestration
├── app.py                    # Streamlit — 3 tabs (Ask / Audit / About)
├── compare_models.py         # Haiku vs Sonnet via Bedrock invoke_model
├── tests/                    # 5 test files; all use moto / mocks
├── pyproject.toml            # uv project file
├── .env.example              # required environment variables
├── MIGRATION.md              # diff vs the local version
└── README.md
```

## Setup

```bash
# 1. Install deps (uv is required — pip will not pick up our dependency-groups)
uv sync

# 2. Deploy the infra side first
cd ../policy-pal-infra
uv sync
uv run cdk bootstrap
uv run cdk deploy --all --outputs-file cdk.out/outputs.json
uv run python scripts/upload_policies.py
cd -

# 3. Pull the CDK outputs into a .env file here
cp .env.example .env
# Open cdk.out/outputs.json (in policy-pal-infra/) and copy:
#   policy-pal-kb.KnowledgeBaseId        → BEDROCK_KB_ID
#   policy-pal-guardrails.GuardrailId    → BEDROCK_GUARDRAIL_ID
#   policy-pal-guardrails.GuardrailVersion → BEDROCK_GUARDRAIL_VERSION
#   policy-pal-audit.AuditTableName      → DYNAMODB_AUDIT_TABLE
#   policy-pal-kb.DataSourceId           → BEDROCK_DATA_SOURCE_ID

# 4. CLI smoke test
uv run python policy_engine.py

# 5. Streamlit UI
uv run streamlit run app.py

# 6. Haiku vs Sonnet benchmark
uv run python compare_models.py
```

## Pipeline

```
User Question
  → Comprehend                 (PII detection + redaction)
  → Bedrock Guardrails INPUT   (prompt attack, denied topics, word filter)
  → Bedrock Knowledge Base     (top-3 semantic retrieval, S3 Vectors)
  → Bedrock invoke_model       (Claude Haiku 4.5 with guardrailIdentifier)
  → Bedrock Guardrails OUTPUT  (PII mask, grounding intervention)
  → Local grounding/relevance  (because Bedrock hides the score)
  → Cost calc                  ($0.80 in / $4.00 out per MTok)
  → DynamoDB put_item          (audit row)
  → PolicyResponse
```

(Observability via OTel span attributes at the AgentCore Runtime
boundary — see MIGRATION §6 for the full pre/post-conversion picture.)

## Required environment variables

See `.env.example`. The app surfaces "BEDROCK_KB_ID is not set" errors
in the UI when you forget — but it is much faster to fill `.env` once
and re-read.

## Tests

```bash
uv run pytest -v
```

Every test runs offline. AWS clients are stubbed via
[`moto`](https://github.com/getmoto/moto) (DynamoDB, CloudWatch) and
`unittest.mock.patch` (Bedrock, Comprehend). No credentials, no network.

Test file map:

- `test_pii_scrubber.py` — Comprehend response mocking, threshold filtering
- `test_retriever.py` — Bedrock KB retrieval, throttling retry,
  `test_kb_retry_on_throttling`
- `test_guardrails.py` — input/output guardrail action parsing,
  `test_grounding_score_computed_locally`
- `test_audit.py` — DynamoDB write/query via moto,
  `test_audit_log_writes_to_dynamodb`, Decimal conversion, GSI queries
- `test_policy_engine.py` — five end-to-end pipeline scenarios
  (normal query, PII, out of scope, prompt injection, denied topic)

## Where this falls short

See [`MIGRATION.md`](./MIGRATION.md) §5 for the three gaps AWS still
does not close (retrieval transparency, hybrid search, per-team cost
governance). Don't deploy this to production without reading that
section.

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
aws xray update-trace-segment-destination --destination CloudWatchLogs --region us-east-1

# Project one-time setup
uv run agentcore configure -e agent.py --non-interactive --requirements-file requirements.txt
# memory: episodic strategy at /policy-pal/global/episodes/ (see Task 9 in the plan for details)

# Deploy
uv run agentcore launch --auto-update-on-conflict

# Run UI against deployed agent
uv run streamlit run app.py

# Tear down (memory + runtime billed while they exist)
uv run agentcore destroy
```

> ⚠️ The blog-demo deploy runs without an inbound authorizer and uses
> AWS-managed KMS keys. For production use see MIGRATION §6 "Production
> gaps".

## Teardown

This repo runs locally — there is nothing to tear down here. To destroy
the infra side:

```bash
cd ../policy-pal-infra && uv run cdk destroy --all
```

---

> **AI Disclaimer:** A significant portion of this codebase was generated
> with AI assistance (Anthropic Claude). The code has been reviewed and
> tested, but users should validate behaviour for their specific AWS
> environments and compliance requirements.

*Part of the data-slug.com enterprise LLM learning series.*
