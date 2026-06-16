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

Scoring against each category's *expected* outcome (HIGH for factual
lookups, LOW for borderline/edge, NONE for adversarial/out-of-scope), the
baseline scored 36/50 (72%) and every memory configuration scored 34/50
(68%). Memory shifted the failure mode but didn't reduce the total error
rate — episodic made the assistant over-cautious, semantic made it
over-confident, and neither improved refusal accuracy on adversarial
or out-of-scope inputs.

See [`correctness-analysis.md`](./correctness-analysis.md) for the full
per-bucket breakdown, and [`question-level-analysis.md`](./question-level-analysis.md)
for the question-by-question drill-down — including the 30/12/8
consensus-right/consensus-wrong/disagreement split, the 8 questions where
memory actually mattered, and the per-category accuracy heatmap.

The earlier "% HIGH" framing in the `bench-*.md` reports is misleading —
the stress suite is built to probe both happy paths and edge cases, so
"more HIGH" isn't the same as "more correct". The Markdown reports in
this directory are kept for raw latency/cost data; for correctness use
`correctness-analysis.md`.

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
