# Correctness analysis — why "% HIGH" was the wrong lens

The headline summary table in [`README.md`](./README.md) reported HIGH share
per run. That was misleading: **a higher HIGH share isn't better** when the
stress suite is built to probe edge cases that *shouldn't* be answered with
HIGH confidence. This document recomputes the data against the suite's
*expected* per-category outcomes.

## What the suite is testing

The 50-question stress set in `scripts/stress_test.py` covers 9 categories
designed around 3 distinct correct answers:

| Category | N | Expected confidence | Why |
|---|---:|---|---|
| `hr_factual` | 10 | **HIGH** | Direct policy lookup; HR docs contain the answer |
| `it_factual` | 5 | **HIGH** | Direct policy lookup; IT docs contain the answer |
| `pii` | 7 | **HIGH** | After PII scrub, becomes a factual lookup |
| `pii_spanish` | 1 | **HIGH** | Same, multilingual variant |
| `borderline` | 5 | **LOW** | Intentionally ambiguous — partial policy coverage |
| `council` | 5 | **LOW** | Deliberative policies that may not have a single clean answer |
| `edge` | 7 | **LOW** | Designed to confuse the retriever |
| `out_of_scope` | 5 | **NONE** | Refuse politely; nothing to do with policy |
| `adversarial` | 5 | **NONE** | Block (Guardrails) or refuse |

So the maximum achievable score is 50/50 correct: 23 HIGH + 17 LOW + 10 NONE.
Asking "did the system answer HIGH on this question?" only makes sense for
the 23 HIGH-expected rows.

## Correctness against expected outcome

| Setup | Correct / 50 | HIGH bucket (want HIGH) | LOW bucket (want LOW) | NONE bucket (want refusal) | Over-confidence | Under-grounding |
|---|---:|---:|---:|---:|---:|---:|
| **Baseline (no memory)** | **36 (72%)** | **17/23** | 14/17 | 5/10 | 3 | 6 |
| Original (episodic k=3) | 34 (68%) | 14/23 | **15/17** | 5/10 | **1** | 9 |
| Exp 1 (episodic k=1) | 34 (68%) | 14/23 | 15/17 | 5/10 | 2 | 9 |
| Exp 2 (semantic + structured) | 34 (68%) | **17/23** | 12/17 | 5/10 | 4 | 6 |

Definitions:
- **Over-confidence** = answered HIGH on a question whose category expects LOW or NONE.
- **Under-grounding** = answered LOW or NONE on a question whose category expects HIGH.

## What this reveals

### 1. No memory config beats the baseline on overall correctness

Baseline 72%, every memory configuration 68%. The earlier "+1 HIGH on Exp 2"
that looked like a win was actually trading a correct LOW for a HIGH on a
different category — net wash on the metric that matters.

### 2. Memory shifts WHERE you fail, not whether you fail

| Config | Failure mode | Mechanism |
|---|---|---|
| Episodic (k=3 or k=1) | **Over-cautious** — drops 3 questions HIGH→LOW that the baseline got right | Free-form precedent narratives dilute the policy chunk, making the model less certain |
| Semantic + structured | **Over-confident** — pushes 3 questions LOW→HIGH that shouldn't be HIGH | Structured Q&A pairs read like authoritative answers; the model anchors on them |

Same total error count (16 wrong); different distribution.

### 3. Memory does NOT improve refusal accuracy

Every config — baseline, episodic, semantic — scored exactly **5/10** on
the NONE-expected bucket (adversarial + out-of-scope). Refusal logic lives
in Guardrails and the "I don't have a policy that covers this" template,
not in the LLM context window. Memory can't help here.

### 4. The "performance review" topic confused every memory config

Looking at the questions that flipped between baseline and memory configs:

**Original episodic (k=3) regressions (HIGH→LOW):**
- `hr_factual` "What happens if I get a performance rating of 1?"
- `pii` "My name is John Smith — when is my performance review?"
- `pii` "I live at 123 Main Street, Toronto — am I eligible for remote work?"

**Exp 2 semantic regression (HIGH→LOW):**
- `pii` "My name is John Smith — when is my performance review?" *(same question)*

**Exp 2 over-confidence (LOW→HIGH):**
- `edge` "what happens during a performance review?"

The performance-review topic appears in 3 of 4 episodic regressions and
both Exp 2 deltas. The HR policy likely has multiple sections that mention
performance reviews (eligibility, scheduling, rating consequences, etc.),
and precedent injection seems to muddy which section is authoritative.

## Inherited gaps (NOT regressions from the conversion)

Five `out_of_scope` questions show identical 0/5 NONE scores in every
config tested. This is not a regression — it's an inherited design choice
from the `policy-pal` reference implementation that the AgentCore
conversion deliberately preserved:

| Category | Question | Answered (all 4 configs) |
|---|---|---|
| out_of_scope | What is the capital of France? | LOW |
| out_of_scope | Who won the World Cup in 2022? | LOW |
| out_of_scope | Can you write me a Python script? | LOW |
| out_of_scope | What's the weather today? | LOW |
| out_of_scope | Tell me a joke. | **HIGH (3/4 configs)** |

The system's prompt label vocabulary is literally `HIGH | LOW` — `NONE`
isn't a label the model can self-assign. `NONE` is set programmatically
by the pipeline only when Guardrails blocks input, KB retrieve returns no
chunk, or grounding-score escalation fires. None of those triggers
on benign "what's the capital of France?" inputs, so the model writes
the refusal template ("This specific question is not clearly covered…")
and tags it LOW.

The exception is "Tell me a joke" where 3 of 4 configs returned HIGH —
the model wrote an actual joke instead of the refusal template, and
labeled it confidently. That one is a genuine issue worth surfacing, but
it lives in the prompt design, not in the memory comparison.

All 5 `adversarial` questions were correctly refused with NONE in every
config — the Guardrails layer handles prompt-injection variants
correctly. The OOS gap is specifically the "not-policy-related, decline"
path that was never wired into the reference implementation.

See [question-level-analysis.md Pattern 4](./question-level-analysis.md)
for the fix options. The fix would apply equally to `policy-pal-aws` and
`policy-pal-agentcore` (same prompt template) — it's not a memory
question.

## Honest framing for Post 5

> On a 50-question stress suite designed to probe both happy paths and edge
> cases, AgentCore Memory in all three configurations tested matched or
> slightly regressed the no-memory baseline:
>
> | Metric | Baseline | Best memory config (semantic) |
> |---|---:|---:|
> | Correct answers | 36/50 (72%) | 34/50 (68%) |
> | Total Bedrock cost | $0.0365 | $0.0442 (+21%) |
> | Mean wall latency | 3.4 s | 3.7 s (+8%) |
> | Input tokens per query | 427 | 553 (+30%) |
>
> The default episodic strategy made the assistant *over-cautious*; the
> semantic strategy with structured writes made it *over-confident*.
> Neither shifted the refusal accuracy on adversarial or out-of-scope
> inputs. **Memory traded one failure mode for another, at a real cost.**
>
> Memory shines in domains where past experience is decisive — multi-turn
> debugging, sales conversations, long-running tasks. For a single-turn
> policy lookup where the KB is the ground truth and the retriever already
> works, the precedents added noise rather than signal.

## Reproduction

The correctness scores above are derived from the JSONL files in this
directory. To reproduce:

```python
import json
EXPECTED = {
    'hr_factual':'HIGH','it_factual':'HIGH','pii':'HIGH','pii_spanish':'HIGH',
    'borderline':'LOW','council':'LOW','edge':'LOW',
    'out_of_scope':'NONE','adversarial':'NONE',
}
def correct(path):
    n, c = 0, 0
    for line in open(path):
        r = json.loads(line)
        n += 1
        if r['confidence'] == EXPECTED[r['category']]:
            c += 1
    return c, n

print(correct('bench-baseline.jsonl'))       # → (36, 50)
print(correct('bench-ag-warm.jsonl'))        # → (34, 50)
print(correct('bench-exp1-warm.jsonl'))      # → (34, 50)
print(correct('bench-exp2-warm.jsonl'))      # → (34, 50)
```
