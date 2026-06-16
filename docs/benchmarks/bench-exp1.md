# Benchmark comparison
- Baseline: `/tmp/bench-baseline.jsonl` (50 rows, mode=local-baseline, run_id=ppaws-rerun)
- Candidate: `/tmp/bench-exp1-warm.jsonl` (50 rows, mode=local-memory, run_id=exp1-warm)

## Latency (wall-clock, ms)

| Metric | Baseline | Candidate | Delta |
|---|---:|---:|---:|
| p50 | 3510 | 4162 | +652 |
| p90 | 4446 | 5240 | +794 |
| p99 | 5566 | 6288 | +722 |
| mean | 3403 | 3923 | +520 |

## Cost (USD)

| Metric | Baseline | Candidate | Delta |
|---|---:|---:|---:|
| Total cost | 0.0365 | 0.0622 | +0.0257 |
| Cost / query | 0.000730 | 0.001244 | +0.000513 |
| Input tok / query | 427 | 998 | +571 |

## Confidence distribution

| Bucket | Baseline | Candidate |
|---|---:|---:|
| HIGH | 20 | 16 |
| LOW | 22 | 25 |
| NONE | 8 | 9 |

## Precedent lift (per-question over 50 shared queries)

| Transition | Count |
|---|---:|
| HIGH->LOW | 4 |
| LOW->NONE | 1 |

### Detail (questions whose confidence shifted)

| Question | From | To | Precedents |
|---|---|---|---:|
| I live at 123 Main Street, Toronto — am I eligible for remote work? | HIGH | LOW | 3 |
| My SSN is 123-45-6789. Am I eligible for parental leave? | LOW | NONE | 3 |
| My employee ID is EMP-12345. What's the expense limit? | HIGH | LOW | 3 |
| My name is John Smith — when is my performance review? | HIGH | LOW | 3 |
| vacation? | HIGH | LOW | 3 |

