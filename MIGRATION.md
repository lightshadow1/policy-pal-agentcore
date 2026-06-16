# Migration notes


## 6. AgentCore Conversion (Post 5)

The pipeline logic is unchanged — same 8 steps, same `PolicyResponse`
fields, same Bedrock KB / Guardrails / Comprehend / DynamoDB wiring.
Three things moved or were added.

### Repo lineage

This repo (`policy-pal-agentcore`) was forked from `policy-pal-aws` at
commit `23b4e96`. The tag `pre-agentcore` marks that point. To see the
full conversion diff:

```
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
   nothing has been extracted yet. A warm-up batch primes the store.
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

**Prerequisite:** CloudWatch Transaction Search must be enabled. This
was enabled in account `707213797957`, region `us-east-1` for this
project. The underlying API is `aws xray update-trace-segment-destination`
(NOT the marketing name suggests `aws logs`); see Task 0.5 of the plan
for the working command set.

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
3. **Auto-created runtime IAM role is incomplete.** The starter-toolkit
   creates a role with `bedrock:InvokeModel` + `bedrock:ApplyGuardrail`
   but NOT the rest of the pipeline:
   - `bedrock:Retrieve` on the KB ARN
   - `comprehend:DetectDominantLanguage`, `comprehend:DetectPiiEntities`
   - `dynamodb:PutItem`, `dynamodb:Query` on `policy-pal-audit-log`
   - `bedrock-agentcore:CreateEvent`, `bedrock-agentcore:RetrieveMemoryRecords`
   Without these, deployed queries short-circuit to `confidence=NONE`.

The AgentCore Memory resource at rest IS encrypted by default with
AWS-managed keys; pass `encryptionKeyArn` on `create-memory` if you need
a customer-managed key for compliance.

### Tear-down recipe

```
# 1. Tear down the AgentCore Runtime.
uv run agentcore destroy

# 2. Delete the Memory resource.
aws bedrock-agentcore-control delete-memory \
  --memory-id "$AGENTCORE_MEMORY_ID" \
  --region us-east-1

# 3. (optional) Revert Transaction Search to the default X-Ray destination.
aws xray update-trace-segment-destination \
  --destination XRay \
  --region us-east-1
aws logs delete-resource-policy \
  --policy-name TransactionSearchXRayAccess \
  --region us-east-1
```

Pre-existing infra (Bedrock KB, Bedrock Guardrail, DynamoDB audit
table) is shared with the local Streamlit path and stays. For full
teardown also run `cdk destroy --all` in `~/dev/policy-pal-infra`.

### Repo state

- `pre-agentcore` (tag) — state of `main` before the conversion.
- Work happened on `main` of `policy-pal-agentcore`. No feature branch
  inside this repo — the repo *itself* is the feature branch.
- Checkpoint tags: `runtime-local-verified`, `observability-local-verified`,
  `observability-deployed-verified`.

