# Policy Pal — repo map and eval architecture

## Sibling repos under `~/dev/`

| Repo | Role | Branch |
|---|---|---|
| `policy-pal` | Local backend (Streamlit + Anthropic API direct). Source of truth for `policy_engine.ask_policy` reference impl. | `main` |
| `policy-pal-aws` | **This repo.** AWS-native reimplementation (Bedrock + Comprehend PII). Exposes the same `policy_engine.ask_policy` signature so eval tooling is portable. | `main` |
| `policy-pal-infra` | CDK / infra. | `main` |
| `policy-pal-2` | Empty placeholder (`cdk.out/` only, no commits). Ignore unless explicitly asked. |
| `post_3` | Blog post integration test (`test_integration.py`). **Not a git repo** — uncommitted on disk. |
| `council` | Multi-agent boardroom; produces deliberative policies that land in `policy-pal/policies/`. Branch `ai2_parallel`. |

## Evaluation tooling — three different things, easy to confuse

| Artifact | Lives in | Purpose | Output |
|---|---|---|---|
| `scripts/stress_test.py` | **policy-pal-aws** (this repo) | 50-question stress suite across 9 buckets (hr_factual, it_factual, borderline, pii, pii_spanish, out_of_scope, adversarial, council, edge). Designed to run against **either** backend — `sys.path.insert` + import `policy_engine.ask_policy`. | JSONL via `--output` |
| `scripts/stress_compare.py` | **policy-pal-aws** | Diff two stress JSONL files (local vs AWS) row-by-row. | stdout / report |
| `compare_models.py` | **policy-pal** | 8 hand-coded cases × Haiku vs Sonnet (intra-backend model comparison, **not** cross-backend). | `comparison_report.csv` (16 rows) |
| `tests/test_*.py` | **policy-pal** | Pytest unit tests for guardrails, PII scrubber, policy engine. Not for performance. |
| `test_benchmarks.py` | **council** | 12 `PolicyScenario` cases including 3 `edge_*` "stress" scenarios for boardroom graphs. |

### Running stress comparison end-to-end

```bash
cd policy-pal-aws && uv run python scripts/stress_test.py --output /tmp/aws_stress.jsonl
cd ../policy-pal  && uv run python scripts/stress_test.py --output /tmp/local_stress.jsonl
cd ../policy-pal-aws && uv run python scripts/stress_compare.py \
    --local /tmp/local_stress.jsonl --aws /tmp/aws_stress.jsonl
```

The `--run-id` flag tags each query's `user` field as `<run-id>_qNN`, which then shows up in `policy-pal/audit_log.csv` when running against the local backend. Example: run-id `stress_local_1777774436` produced rows `stress_local_1777774436_q01`–`_q50` on 2026-05-02.

## Key constraint

`policy_engine.ask_policy` must keep an identical signature in both `policy-pal` and `policy-pal-aws`. Breaking that breaks the entire eval pipeline. Same for `PolicyResponse` field names consumed by `stress_test.py` (`confidence`, `source`, `retrieval_score`, `grounding_score`, `guardrail_*`, `latency_ms`, `input_tokens`, `output_tokens`, `cost_usd`, `pii_summary`, `pii_removed`, `escalate`, `answer`, `request_id`).
