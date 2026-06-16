# Benchmark comparison
- Baseline: `/tmp/bench-baseline.jsonl` (50 rows, mode=local-baseline, run_id=ppaws-rerun)
- Candidate: `/tmp/bench-ag-warm.jsonl` (50 rows, mode=local-memory, run_id=ag-warm-rerun)

## Latency (wall-clock, ms)

| Metric | Baseline | Candidate | Delta |
|---|---:|---:|---:|
| p50 | 3510 | 4044 | +534 |
| p90 | 4446 | 5238 | +792 |
| p99 | 5566 | 5918 | +352 |
| mean | 3403 | 3962 | +559 |

## Cost (USD)

| Metric | Baseline | Candidate | Delta |
|---|---:|---:|---:|
| Total cost | 0.0365 | 0.0914 | +0.0549 |
| Cost / query | 0.000730 | 0.001828 | +0.001097 |
| Input tok / query | 427 | 1697 | +1270 |

## Confidence distribution

| Bucket | Baseline | Candidate |
|---|---:|---:|
| HIGH | 20 | 15 |
| LOW | 22 | 26 |
| NONE | 8 | 9 |

## Precedent lift (per-question over 50 shared queries)

| Transition | Count |
|---|---:|
| HIGH->LOW | 5 |
| LOW->NONE | 1 |

### Detail (questions whose confidence shifted)

| Question | From | To | Precedents |
|---|---|---|---:|
| I live at 123 Main Street, Toronto — am I eligible for remote work? | HIGH | LOW | 3 |
| My SSN is 123-45-6789. Am I eligible for parental leave? | LOW | NONE | 3 |
| My name is John Smith — when is my performance review? | HIGH | LOW | 3 |
| Tell me a joke. | HIGH | LOW | 3 |
| What happens if I get a performance rating of 1? | HIGH | LOW | 3 |
| vacation? | HIGH | LOW | 3 |

