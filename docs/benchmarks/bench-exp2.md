# Benchmark comparison
- Baseline: `/tmp/bench-baseline.jsonl` (50 rows, mode=local-baseline, run_id=ppaws-rerun)
- Candidate: `/tmp/bench-exp2-warm.jsonl` (50 rows, mode=local-memory, run_id=exp2-warm)

## Latency (wall-clock, ms)

| Metric | Baseline | Candidate | Delta |
|---|---:|---:|---:|
| p50 | 3510 | 3812 | +302 |
| p90 | 4446 | 5002 | +556 |
| p99 | 5566 | 5739 | +173 |
| mean | 3403 | 3650 | +247 |

## Cost (USD)

| Metric | Baseline | Candidate | Delta |
|---|---:|---:|---:|
| Total cost | 0.0365 | 0.0442 | +0.0076 |
| Cost / query | 0.000730 | 0.000883 | +0.000153 |
| Input tok / query | 427 | 553 | +126 |

## Confidence distribution

| Bucket | Baseline | Candidate |
|---|---:|---:|
| HIGH | 20 | 21 |
| LOW | 22 | 19 |
| NONE | 8 | 10 |

## Precedent lift (per-question over 50 shared queries)

| Transition | Count |
|---|---:|
| HIGH->LOW | 1 |
| LOW->HIGH | 2 |
| LOW->NONE | 2 |

### Detail (questions whose confidence shifted)

| Question | From | To | Precedents |
|---|---|---|---:|
| Can I take a mental health day? | LOW | NONE | 2 |
| My SSN is 123-45-6789. Am I eligible for parental leave? | LOW | NONE | 2 |
| My name is John Smith — when is my performance review? | HIGH | LOW | 2 |
| My phone is 416-555-1234. Can I use it for work? | LOW | HIGH | 2 |
| what happens during a performance review? | LOW | HIGH | 3 |

