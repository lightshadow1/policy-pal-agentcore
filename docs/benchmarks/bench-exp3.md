# Benchmark comparison
- Baseline: `/tmp/bench-baseline-borderline.jsonl` (30 rows, mode=local-baseline, run_id=ppaws-rerun)
- Candidate: `/tmp/bench-exp3-warm.jsonl` (30 rows, mode=local-memory, run_id=exp3-warm)

## Latency (wall-clock, ms)

| Metric | Baseline | Candidate | Delta |
|---|---:|---:|---:|
| p50 | 3154 | 3630 | +476 |
| p90 | 4331 | 4252 | -79 |
| p99 | 5101 | 7061 | +1960 |
| mean | 3066 | 3203 | +137 |

## Cost (USD)

| Metric | Baseline | Candidate | Delta |
|---|---:|---:|---:|
| Total cost | 0.0172 | 0.0194 | +0.0022 |
| Cost / query | 0.000572 | 0.000646 | +0.000074 |
| Input tok / query | 322 | 371 | +49 |

## Confidence distribution

| Bucket | Baseline | Candidate |
|---|---:|---:|
| HIGH | 0 | 0 |
| LOW | 22 | 22 |
| NONE | 8 | 8 |

## Precedent lift

No confidence transitions between the two runs (question-level outcomes identical).

