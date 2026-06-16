# Benchmark artifacts — AgentCore Memory comparison

Data captured during the conversion from `policy-pal-aws` (baseline,
no memory) to `policy-pal-agentcore` (AgentCore Runtime + Memory).

## Runs included

| File | Run ID | Mode | Memory config |
|---|---|---|---|
| `bench-baseline.jsonl` | `ppaws-rerun` | local-baseline (in policy-pal-aws) | none |
| `bench-ag-cold.jsonl` | `ag-cold-rerun` | local-memory | episodic, k=3, cold memory |
| `bench-ag-warm.jsonl` | `ag-warm-rerun` | local-memory | episodic, k=3, warm memory |
| `bench-exp1-cold.jsonl` / `bench-exp1-warm.jsonl` | `exp1-cold` / `exp1-warm` | local-memory | episodic, **k=1** |
| `bench-exp2-cold.jsonl` / `bench-exp2-warm.jsonl` | `exp2-cold` / `exp2-warm` | local-memory | **semantic strategy + structured Q/A writes** |
| `bench-exp3-cold.jsonl` / `bench-exp3-warm.jsonl` | `exp3-cold` / `exp3-warm` | local-memory | episodic, k=3, **borderline subset (30 Qs)** |

## Reports

| File | Comparison |
|---|---|
| `bench-headline.md` | Baseline vs Original AgentCore warm (episodic k=3) |
| `bench-precedent-lift.md` | AgentCore cold vs warm (isolated memory effect) |
| `bench-exp1.md` | Baseline vs Exp 1 warm (episodic k=1) |
| `bench-exp2.md` | Baseline vs Exp 2 warm (semantic structured) |
| `bench-exp3.md` | Baseline (borderline-only) vs Exp 3 warm |

## Headline finding

Across 50 HR/IT policy questions, AgentCore Memory in its default
configuration (episodic strategy, k=3) **regressed** HIGH-confidence
share from 40% → 30% while adding ~$0.001/query in cost and ~560 ms
in latency. The semantic strategy with structured Q/A writes was the
only configuration that matched or marginally beat the baseline
(42% HIGH at $0.044 total, vs 40% / $0.037).

See the individual `*.md` reports for the full latency / cost / confidence
breakdowns.

## Reproduction

The benchmark scripts live at `scripts/benchmark.py` and
`scripts/benchmark_compare.py`. To reproduce:

1. Deploy CDK infra: `cd ~/dev/policy-pal-infra && uv run cdk deploy --all --outputs-file cdk.out/outputs.json && uv run python scripts/upload_policies.py`
2. Sync .env to both repos from `cdk.out/outputs.json`
3. Capture baseline in `policy-pal-aws`: `uv run python scripts/benchmark.py --mode local-baseline --output /tmp/bench-baseline.jsonl`
4. Re-create AgentCore Memory + Runtime in `policy-pal-agentcore`
5. Cold + warm runs (separated by 180s sleep)
6. Compare with `scripts/benchmark_compare.py`

Total cost: ~$2 per full 4-config sweep.
