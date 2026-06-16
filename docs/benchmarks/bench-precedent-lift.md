# Benchmark comparison
- Baseline: `/tmp/bench-ag-cold.jsonl` (50 rows, mode=local-memory, run_id=ag-cold-rerun)
- Candidate: `/tmp/bench-ag-warm.jsonl` (50 rows, mode=local-memory, run_id=ag-warm-rerun)

## Latency (wall-clock, ms)

| Metric | Baseline | Candidate | Delta |
|---|---:|---:|---:|
| p50 | 3768 | 4044 | +277 |
| p90 | 5208 | 5238 | +30 |
| p99 | 6472 | 5918 | -554 |
| mean | 3701 | 3962 | +261 |

## Cost (USD)

| Metric | Baseline | Candidate | Delta |
|---|---:|---:|---:|
| Total cost | 0.0528 | 0.0914 | +0.0386 |
| Cost / query | 0.001056 | 0.001828 | +0.000772 |
| Input tok / query | 770 | 1697 | +926 |

## Confidence distribution

| Bucket | Baseline | Candidate |
|---|---:|---:|
| HIGH | 15 | 15 |
| LOW | 26 | 26 |
| NONE | 9 | 9 |

## Precedent lift (per-question over 50 shared queries)

| Transition | Count |
|---|---:|
| HIGH->LOW | 1 |
| LOW->HIGH | 1 |

### Detail (questions whose confidence shifted)

| Question | From | To | Precedents |
|---|---|---|---:|
| My employee ID is EMP-12345. What's the expense limit? | LOW | HIGH | 3 |
| What happens if I get a performance rating of 1? | HIGH | LOW | 3 |

