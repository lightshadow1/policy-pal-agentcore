# policy-pal-agentcore

The **Amazon Bedrock AgentCore** variant of
[`policy-pal-aws`](https://github.com/lightshadow1/policy-pal-aws) — same
8-step pipeline, same `PolicyResponse` shape, same dataclasses, but the
deployment, observability, and memory plumbing now run on AgentCore
managed services. Post 5 in the
[data-slug.com enterprise LLM learning series](https://www.data-slug.com).

| Concern | This repo | Was (in `policy-pal-aws`) |
|---|---|---|
| Deployment | AgentCore Runtime (`@app.entrypoint`, direct-code .zip) | `streamlit run app.py` (local) |
| Observability | OTel span attributes auto-instrumented by AgentCore | CloudWatch `put_metric_data` (deleted) |
| Memory | AgentCore Memory (episodic strategy, pooled namespace) | none |
| PII scrubbing | Amazon Comprehend (unchanged) | Amazon Comprehend |
| Retrieval | Bedrock Knowledge Base + S3 Vectors (unchanged) | Bedrock Knowledge Base + S3 Vectors |
| Guardrails | Bedrock Guardrails (unchanged) | Bedrock Guardrails |
| Audit log | DynamoDB (unchanged) | DynamoDB + CloudWatch |

If you want the local "no cloud, just regex and the Anthropic SDK"
starting point, read [`policy-pal`](https://github.com/lightshadow1/policy-pal)
first. If you want the AWS-native port without AgentCore, read
[`policy-pal-aws`](https://github.com/lightshadow1/policy-pal-aws) — this
repo assumes you have already.

## Repos in this series

- **[`policy-pal`](https://github.com/lightshadow1/policy-pal)** — laptop
  starting point; regex PII, keyword retrieval, CSV audit, Anthropic SDK.
- **[`policy-pal-infra`](../policy-pal-infra)** — AWS CDK provisioning
  the four Bedrock / DynamoDB backends.
- **[`policy-pal-aws`](https://github.com/lightshadow1/policy-pal-aws)** —
  the enterprise port. Same pipeline, AWS-native components. The
  "before" baseline for this repo.
- **`policy-pal-agentcore`** — *(this repo)* the AgentCore variant.
  Managed deployment + Memory + Observability on top of the same Bedrock
  backends.
- **[`council`](../council)** — orthogonal: multi-agent deliberation
  producing deliberative policies that land in this corpus.

## Project structure

```
policy-pal-agentcore/
├── policies/                       # raw .txt files; uploaded to S3 by infra repo
│   ├── hr_policy.txt
│   ├── it_policy.txt
│   └── (council-deliberated policies)
├── pii_scrubber.py                 # Amazon Comprehend (unchanged)
├── retriever.py                    # Bedrock Knowledge Base (unchanged)
├── guardrails.py                   # Bedrock Guardrails + local grounding score (unchanged)
├── audit.py                        # DynamoDB only — CloudWatch metrics deleted in Task 5
├── policy_engine.py                # 8-step pipeline orchestration (+ memory injection)
├── agent.py                        # AgentCore Runtime entrypoint (@app.entrypoint + OTel spans)
├── policy_client.py                # Streamlit's bridge — local vs deployed mode switch
├── memory_client.py                # AgentCore Memory wrapper (create_event + retrieve_memory_records)
├── app.py                          # Streamlit — 3 tabs (Ask / Audit / About)
├── compare_models.py               # Haiku vs Sonnet via Bedrock invoke_model
├── scripts/
│   ├── stress_test.py              # 50-question correctness harness
│   ├── stress_compare.py           # cross-backend diff
│   ├── benchmark.py                # latency / cost / confidence / precedent capture
│   ├── benchmark_compare.py        # Markdown comparison report generator
│   └── chunking_test.py            # KB chunking strategy comparison
├── tests/                          # 9 test files — all offline, no AWS credentials needed
├── docs/
│   ├── framework.md                # the enterprise-AI adoption methodology
│   ├── benchmarks/                 # benchmark data + correctness analysis
│   │   ├── README.md
│   │   ├── correctness-analysis.md
│   │   ├── question-level-analysis.md
│   │   └── bench-*.jsonl + bench-*.md
│   └── superpowers/plans/          # the 16-task conversion plan
├── pyproject.toml                  # uv project file
├── .env.example                    # required environment variables (including AGENTCORE_*)
├── MIGRATION.md                    # §6 covers the AgentCore conversion
└── README.md
```

## Setup

```bash
# 1. Install deps (uv is required — pip will not pick up our dependency-groups)
uv sync

# 2. Deploy the infra side first (or reuse policy-pal-aws's deployment)
cd ../policy-pal-infra
uv sync
uv run cdk bootstrap
uv run cdk deploy --all --outputs-file cdk.out/outputs.json
uv run python scripts/upload_policies.py
cd -

# 3. Pull the CDK outputs into a .env file here
cp .env.example .env
# Open cdk.out/outputs.json (in policy-pal-infra/) and copy:
#   policy-pal-kb.KnowledgeBaseId          → BEDROCK_KB_ID
#   policy-pal-guardrails.GuardrailId      → BEDROCK_GUARDRAIL_ID
#   policy-pal-guardrails.GuardrailVersion → BEDROCK_GUARDRAIL_VERSION  (set to DRAFT)
#   policy-pal-audit.AuditTableName        → DYNAMODB_AUDIT_TABLE
#   policy-pal-kb.DataSourceId             → BEDROCK_DATA_SOURCE_ID

# 4. CLI smoke test (in-process, no AgentCore Runtime required)
uv run python policy_engine.py

# 5. Streamlit UI (local mode — calls ask_policy in-process)
uv run streamlit run app.py

# 6. Haiku vs Sonnet benchmark
uv run python compare_models.py
```

See [Deploy with AgentCore](#deploy-with-agentcore) below for the deployed
path.

## Pipeline

```
User Question
  → Comprehend                 (PII detection + redaction)
  → Bedrock Guardrails INPUT   (prompt attack, denied topics, word filter)
  → Bedrock Knowledge Base     (top-3 semantic retrieval, S3 Vectors)
  → AgentCore Memory retrieve  (top-3 precedents from /policy-pal/global/episodes/)   ← new
  → Bedrock invoke_model       (Claude Haiku 4.5 with guardrailIdentifier)
  → Bedrock Guardrails OUTPUT  (PII mask, grounding intervention)
  → Local grounding/relevance  (because Bedrock hides the score)
  → Cost calc                  ($0.80 in / $4.00 out per MTok)
  → DynamoDB put_item          (audit row)
  → AgentCore Memory write     (USER + ASSISTANT pair, HIGH-confidence only)          ← new
  → PolicyResponse
```

When deployed on AgentCore Runtime, four OTel span attributes are also
set at the entrypoint: `policy.latency_ms`, `policy.cost_usd`,
`policy.confidence`, `policy.escalated`. These flow to CloudWatch GenAI
observability automatically — `emit_metric()` from the old
`policy-pal-aws` audit module is gone (deleted in Task 5).

## Required environment variables

See `.env.example`. The new AgentCore-specific entries are:

| Var | Purpose |
|---|---|
| `AGENTCORE_AGENT_ARN` | Blank → local mode; set → Streamlit routes through deployed runtime |
| `AGENTCORE_MEMORY_ID` | Memory resource ID from `agentcore memory create` or boto3 `create_memory` |
| `AGENTCORE_MEMORY_NAMESPACE` | `/policy-pal/global/episodes/` — fixed pooled namespace |

If `AGENTCORE_MEMORY_ID` is unset, `memory_client` no-ops silently. The
pipeline runs identically to the pre-conversion baseline.

## Tests

```bash
uv run pytest -v
```

**88 tests pass**, all offline. AWS clients are stubbed via
[`moto`](https://github.com/getmoto/moto) (DynamoDB) and
`unittest.mock.patch` (Bedrock, Comprehend, AgentCore Memory). No
credentials, no network.

Test file map:

- `test_pii_scrubber.py` — Comprehend response mocking, threshold filtering
- `test_retriever.py` — Bedrock KB retrieval, throttling retry
- `test_guardrails.py` — input/output guardrail action parsing,
  `test_grounding_score_computed_locally`
- `test_audit.py` — DynamoDB write/query via moto, Decimal conversion,
  GSI queries
- `test_policy_engine.py` — pipeline scenarios including PII, OOS,
  prompt injection, guardrail interventions, **precedent injection**,
  **memory write contracts** (scrubbed-question PII safety, HIGH-only filter)
- `test_agent.py` — `@app.entrypoint` shape + OTel span attribute writes
- `test_policy_client.py` — local vs deployed mode switch
- `test_memory_client.py` — `create_event` USER/ASSISTANT pair contract,
  namespace-scoped retrieve, HIGH-only write filter, error swallowing
- `test_runtime_integration.py` — full-stack HTTP integration test via
  `httpx.ASGITransport` over `agent.app`, with mocked AWS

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
runtime's Observability tab shows the four `policy.*` span attributes.

```bash
# Account-level one-time setup
aws xray update-trace-segment-destination --destination CloudWatchLogs --region us-east-1

# Project one-time setup
uv export --no-dev --no-hashes --format requirements-txt -o requirements.txt
uv run agentcore configure -e agent.py --non-interactive --requirements-file requirements.txt

# Memory: episodic strategy at the fixed pooled namespace.
# The CLI's `update-memory` does NOT expose reflectionConfiguration —
# use boto3 directly. See docs/superpowers/plans/...md Task 9 for the
# working create_memory payload.
uv run python -c "
import boto3
c = boto3.client('bedrock-agentcore-control', region_name='us-east-1')
r = c.create_memory(
    name='policy-pal-precedents',
    description='Pooled episodic memory of HIGH-confidence policy Q&As',
    eventExpiryDuration=30,
    memoryStrategies=[{'episodicMemoryStrategy': {
        'name': 'PolicyQAEpisodes',
        'namespaces': ['/policy-pal/global/episodes/'],
        'reflectionConfiguration': {'namespaces': ['/policy-pal/global/episodes/']},
    }}],
)
print('MEMORY_ID:', r['memory']['id'])
"
# Save the printed ID to .env as AGENTCORE_MEMORY_ID.

# Deploy
uv run agentcore launch --auto-update-on-conflict

# Run UI against deployed agent
uv run streamlit run app.py

# Tear down (memory + runtime billed while they exist)
uv run agentcore destroy
aws bedrock-agentcore-control delete-memory --memory-id "$AGENTCORE_MEMORY_ID" --region us-east-1
```

> ⚠️ The blog-demo deploy runs without an inbound authorizer and uses
> AWS-managed KMS keys. The auto-created runtime IAM role lacks
> `bedrock:Retrieve`, `comprehend:Detect*`, and `dynamodb:PutItem` — see
> [`MIGRATION.md`](./MIGRATION.md) §6 "Production gaps" for the list of
> closures required before any real deployment.

## Did adopting AgentCore work?

Short answer from the 50-question stress suite:

| Setup | Correct / 50 | Total cost | Mean latency |
|---|---:|---:|---:|
| `policy-pal-aws` baseline (no memory) | **36 / 50 (72%)** | $0.0365 | 3403 ms |
| Original AgentCore (episodic k=3) | 34 / 50 (68%) | $0.0914 | 3962 ms |
| Episodic k=1 | 34 / 50 (68%) | $0.0622 | 3923 ms |
| Semantic + structured | 34 / 50 (68%) | $0.0442 | 3650 ms |

Memory shifted *where* the assistant fails, not whether it fails.
Episodic strategy made the assistant over-cautious (regressed PII
questions); semantic strategy made it over-confident on terse edge
queries. Refusal accuracy on adversarial and out-of-scope inputs was
identical across every configuration tested.

The full per-question and per-category drilldown lives in
[`docs/benchmarks/`](./docs/benchmarks/) — start with
[`correctness-analysis.md`](./docs/benchmarks/correctness-analysis.md)
for the methodology and
[`question-level-analysis.md`](./docs/benchmarks/question-level-analysis.md)
for the patterns. Of the 6 questions where memory hurt, 5 are fixable
with category-aware strategy routing (~30 lines); 1 is structurally hard.

## Why adopt this anyway?

Not for AI quality — see the table above. The real value lives off-axis:
compliance, operations, procurement, risk reduction. The
[`docs/framework.md`](./docs/framework.md) writeup makes the case
explicitly and offers a 6-principle methodology for taking any local AI
prototype to managed enterprise deployment without overclaiming.

## Where this falls short

[`MIGRATION.md`](./MIGRATION.md):

- §5 — three gaps inherited from `policy-pal-aws` (retrieval transparency,
  hybrid search, per-team cost governance)
- §6 — three AgentCore-specific production gaps (no inbound authorizer,
  log group not KMS-encrypted, auto-created runtime IAM role incomplete)

Don't deploy this to production without reading both sections.

## Teardown

```bash
# 1. AgentCore Runtime + Memory
cd ~/dev/policy-pal-agentcore
uv run agentcore destroy
aws bedrock-agentcore-control delete-memory \
  --memory-id "$AGENTCORE_MEMORY_ID" --region us-east-1

# 2. CDK infra (KB, Guardrail, DDB, S3 Vectors)
cd ../policy-pal-infra && uv run cdk destroy --all
```

CloudWatch Transaction Search (Task 0.5) is a free account-level toggle —
leave it on for future projects, or revert with `aws xray
update-trace-segment-destination --destination XRay`.

---

> **AI Disclaimer:** A significant portion of this codebase was generated
> with AI assistance (Anthropic Claude). The code has been reviewed and
> tested, but users should validate behaviour for their specific AWS
> environments and compliance requirements.

*Part of the [data-slug.com](https://www.data-slug.com) enterprise LLM
learning series — Post 5 (AgentCore conversion).*
