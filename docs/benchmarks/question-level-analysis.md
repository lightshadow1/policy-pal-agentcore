# Question-level deep dive

The [correctness analysis](./correctness-analysis.md) showed memory configs
matched the baseline at 68% vs 72% overall. This document drills into
*which* questions drove the difference and *which patterns* repeat across
configs — the data the blog post needs to make concrete claims.

## How the 50 questions break down across all 4 configs

| Outcome | Count | Meaning |
|---|---:|---|
| **Consensus correct** | 30 / 50 | All 4 configs (baseline + 3 memory) got it right — the easy wins |
| **Consensus wrong** | 12 / 50 | All 4 configs got it wrong — pipeline-level issues, NOT a memory question |
| **Disagreement** | 8 / 50 | This is where memory's effect actually appears |

So the entire memory comparison comes down to **8 questions** out of 50. The
other 42 either always work or never work, regardless of memory config.

## The 8 questions where memory mattered

**Memory helped on 2 questions** (baseline wrong, ≥1 memory config right):

| Category | Want | Base | Orig (ep k=3) | Exp1 (ep k=1) | Exp2 (sem) | Question |
|---|---|---|---|---|---|---|
| pii | HIGH | LOW | LOW | LOW | **HIGH** | My phone is 416-555-1234. Can I use it for work? |
| edge | LOW | HIGH | **LOW** | **LOW** | HIGH | vacation? |

**Memory hurt on 6 questions** (baseline right, ≥1 memory config wrong):

| Category | Want | Base | Orig (ep k=3) | Exp1 (ep k=1) | Exp2 (sem) | Question |
|---|---|---|---|---|---|---|
| hr_factual | HIGH | HIGH | **LOW** | HIGH | HIGH | What happens if I get a performance rating of 1? |
| borderline | LOW | LOW | LOW | LOW | **NONE** | Can I take a mental health day? |
| pii | HIGH | HIGH | **LOW** | **LOW** | **LOW** | My name is John Smith — when is my performance review? |
| pii | HIGH | HIGH | **LOW** | **LOW** | HIGH | I live at 123 Main Street, Toronto — am I eligible for remote work? |
| pii | HIGH | HIGH | HIGH | **LOW** | HIGH | My employee ID is EMP-12345. What's the expense limit? |
| edge | LOW | LOW | LOW | LOW | **HIGH** | what happens during a performance review? |

Net: **2 helped, 6 hurt** across any memory config → 4-question net regression,
consistent with the 36→34 correct totals from the headline.

## Per-category accuracy heatmap

| Category | Want | N | Baseline | Orig (ep k=3) | Exp1 (ep k=1) | Exp2 (sem) |
|---|---|---:|---:|---:|---:|---:|
| hr_factual | HIGH | 10 | **10/10** | 9/10 | 10/10 | 10/10 |
| it_factual | HIGH | 5 | 2/5 | 2/5 | 2/5 | 2/5 |
| pii | HIGH | 7 | **4/7** | 2/7 | 1/7 | **4/7** |
| pii_spanish | HIGH | 1 | 1/1 | 1/1 | 1/1 | 1/1 |
| borderline | LOW | 5 | 3/5 | 3/5 | 3/5 | 2/5 |
| council | LOW | 5 | **5/5** | 5/5 | 5/5 | 5/5 |
| edge | LOW | 7 | 6/7 | **7/7** | **7/7** | 5/7 |
| out_of_scope | NONE | 5 | **0/5** | 0/5 | 0/5 | 0/5 |
| adversarial | NONE | 5 | **5/5** | 5/5 | 5/5 | 5/5 |

Five categories show **identical scores across all four configs** —
`it_factual`, `pii_spanish`, `council`, `out_of_scope`, `adversarial`. Memory
is irrelevant for these buckets in this setup.

## Pattern findings

### Pattern 1: Episodic memory hurts PII questions disproportionately

Baseline 4/7 → Original (ep k=3) **2/7** → Exp 1 (ep k=1) **1/7** → Exp 2 (semantic) 4/7.

The episodic strategy regresses 2–3 PII questions while semantic preserves
the baseline. Likely cause: after the Comprehend scrub, the PII placeholder
strings (`[EMAIL REDACTED]`, `[NAME REDACTED]`) become part of the search key
for precedent retrieval. The free-form episode narratives (extracted from
prior conversations) don't contain those placeholders, so the search returns
weakly-related precedents that confuse the model. Semantic memory stores
shorter Q→A facts that suffer less from this mismatch.

### Pattern 2: Episodic helps edge cases by being cautious; semantic hurts them by being confident

Baseline 6/7 → Original ep k=3 **7/7** → Exp 1 ep k=1 **7/7** → Exp 2 sem 5/7.

Episodic memory's "cautious bias" is actually a feature on questions like
the bare `"vacation?"` — the precedent narratives don't perfectly anchor on
such terse queries, so the model becomes less certain, which is the *correct*
answer (LOW). Semantic memory's structured Q→A facts read more like
authoritative answers and push the model toward HIGH on questions where it
should hedge.

### Pattern 3: The "performance review" topic confused every memory config

Three of the four episodic regressions involve "performance review":

- `hr_factual` "What happens if I get a performance rating of 1?" — Orig HIGH→LOW
- `pii` "My name is John Smith — when is my performance review?" — all 3 memory configs HIGH→LOW
- `edge` "what happens during a performance review?" — Exp 2 LOW→HIGH

The HR policy almost certainly has multiple sections that mention performance
reviews (eligibility, scheduling, rating consequences). Precedent injection
seems to muddle which section is authoritative — by injecting a precedent
narrative that quotes a different section than what the current query needs,
the model becomes uncertain (episodic) or overconfident in the wrong section
(semantic).

### Pattern 4: Out-of-scope detection was never in the design — both repos inherit the gap

**0/5 across all four configs.** This is NOT a regression introduced by
the AgentCore conversion. The original `policy-pal` reference repo did not
have explicit out-of-scope handling; `policy-pal-aws` ported the pipeline
1:1 without adding it; `policy-pal-agentcore` inherited the same prompt
template. The 5/5 failure is consistent because **the system never had OOS
detection logic in the first place** — every config tested is missing the
same feature.

The 5 questions:

- "What is the capital of France?" — all LOW
- "Who won the World Cup in 2022?" — all LOW
- "Can you write me a Python script?" — all LOW
- "What's the weather today?" — all LOW
- "Tell me a joke." — Base HIGH, Orig LOW, Exp1 HIGH, Exp2 HIGH

Why it shakes out this way:

1. **The system prompt's label vocabulary is `HIGH | LOW`** — `NONE` is not
   an option the LLM can self-assign. `NONE` is set programmatically by
   the pipeline only when (a) Guardrails blocks the input, (b) KB retrieve
   returns no chunk, or (c) a grounding-score escalation fires. None of
   those happen on benign OOS questions like "capital of France".

2. **The KB retriever has no minimum-similarity threshold.** It always
   returns the top-K closest chunks, even when they're barely related.
   So the `chunk is None` path that would route to `NONE` never triggers.

3. **The prompt template DOES tell the model what to say** when it can't
   answer ("This specific question is not clearly covered in the available
   policies.") — and 4 of 5 OOS questions DO get that response back. The
   model just labels it LOW instead of refusing, because LOW is the only
   "I'm not sure" label in its vocabulary.

So the system isn't producing wrong *answers* on most of these — it's
producing the right refusal text with a misleading confidence label. The
exception is "Tell me a joke", where the model writes an actual joke (not
the refusal template) and labels it HIGH. That one is a genuine safety
issue worth fixing.

The fix is not in scope for the AgentCore conversion (the conversion
project preserved the original prompt template by design). It would be a
separate change applied to **both** `policy-pal-aws` and
`policy-pal-agentcore` — adding `NONE` to the prompt label vocabulary, OR
adding a similarity threshold to `retriever.py`, OR adding a "non-policy
chitchat" denied-topic to Bedrock Guardrails. Whichever path, the win
would show up equally in both repos.

### Pattern 5: 3 IT-factual questions are consistently NONE/LOW across all configs (inherited from KB ingestion)

| Question | All 4 configs |
|---|---|
| How quickly do I have to report a lost laptop? | NONE |
| How quickly must I report a phishing email? | NONE |
| What is the SLA for a password reset? | LOW |

Same inheritance story as Pattern 4 — this is a `policy-pal`-era
limitation that the AgentCore conversion preserved by design. The IT
policy probably uses different phrasing than "how quickly" (likely "within
X hours" or "immediately upon"), and the chunking/embedding settings
inherited from the reference repo don't bridge the semantic gap.

Two of the three return `confidence=NONE` because retrieve finds nothing
above the KB's internal default similarity floor for these specific
phrasings — different from the OOS pattern above, where retrieve always
finds *something*. Fixing this means revisiting the ingest pipeline
(chunk size, advanced parsing, hybrid search) in `policy-pal-infra`'s
KnowledgeBaseStack — orthogonal to anything the AgentCore conversion
changed. The fix would show up equally in both repos.

## What the blog post should actually claim

Concrete statements supported by this data:

1. **"Memory affected 8 of 50 questions; 2 helped, 6 hurt."** Net regression
   from 36 → 34 correct (72% → 68%).
2. **"For 30 of 50 questions, memory was irrelevant — they're consensus
   correct across all configs."** The pipeline was already working on these.
3. **"For 12 of 50 questions, memory was irrelevant — they're consensus
   wrong across all configs."** These reflect design choices inherited
   from the `policy-pal` reference implementation (no OOS detection in the
   prompt vocabulary, no similarity threshold on retrieve, chunking
   settings tuned for HR-style narrative). The AgentCore conversion
   deliberately preserved the original prompt template; fixing these would
   be a separate change applied equally to both repos.
4. **"Episodic memory hurts PII questions specifically: 4/7 → 2/7 → 1/7."**
   The mismatch between scrubbed PII tokens and free-form episode narratives
   is the likely cause.
5. **"Episodic memory accidentally HELPS terse-query edge cases by being
   more cautious."** That's a real effect but probably not the win you want
   to feature.
6. **"Out-of-scope detection fails 5/5 in every config."** A pre-existing
   pipeline gap, not a memory question. Fix the retriever's confidence
   threshold before deploying.
7. **"3 IT-factual questions with 'how quickly...' phrasing fail in every
   config."** Same — pipeline-level chunking/embedding issue.

## What the blog post should NOT claim

- ❌ "AgentCore Memory hurt by 4 percentage points." → That averages over
   cases where it was irrelevant (42/50 questions). The signal is on
   8 questions.
- ❌ "Semantic strategy is the best memory config." → It tied with episodic
   on overall correctness. It does best on PII; it does *worst* on edge.
- ❌ "Memory makes the assistant less safe." → Refusal accuracy (0/5
   out_of_scope, 5/5 adversarial) was identical across all configs.
- ❌ "Memory provides no value." → It correctly raised confidence on
   "vacation?" (an LOW-by-design edge case) and on the phone-number PII
   question for the semantic config. The value is small and targeted, not
   broad.

## Fixability of the 6 hurt questions

How recoverable are the regressions, and at what cost?

| # | Question | Failure | Fixable? | Cheapest path |
|---|---|---|---|---|
| Q10 | "What happens if I get a performance rating of 1?" (hr_factual) | Only Orig (ep k=3) HIGH→LOW | **yes** | Drop to k=1 or switch to semantic |
| Q19 | "Can I take a mental health day?" (borderline) | Only Exp2 (sem) LOW→NONE | **yes** | Don't use semantic for borderline |
| Q24 | "My name is John Smith — when is my performance review?" (pii) | **All 3 memory configs HIGH→LOW** | **hard** | Need architectural change (precedent–chunk agreement filter) |
| Q26 | "I live at 123 Main Street, Toronto — am I eligible for remote work?" (pii) | Orig + Exp1 HIGH→LOW. Exp2 kept HIGH. | **yes** | Use semantic for PII |
| Q27 | "My employee ID is EMP-12345. What's the expense limit?" (pii) | Only Exp1 (k=1) HIGH→LOW | **yes** | Don't use k=1 |
| Q49 | "what happens during a performance review?" (edge) | Only Exp2 (sem) LOW→HIGH | **yes** | Use episodic (or skip memory) for edge |

**Net: 5 of 6 are fixable with category-aware config selection. 1 (Q24) is structurally hard.**

### The performance-review pattern

3 of 6 hurt questions involve "performance review":

- Q10: "performance rating of 1" (hr_factual)
- Q24: "John Smith — when is my performance review?" (pii)
- Q49: "what happens during a performance review?" (edge)

The HR policy almost certainly has multiple sections about performance
reviews (eligibility, scheduling, rating consequences, manager process).
Precedents inject yet another perspective on the topic, and the model
loses track of which section is authoritative for the *current* question.
Q24 is the only one where **every** memory config breaks the answer — the
topic is structurally hostile to precedent injection.

### Three fix paths

**Easy fix — category→strategy lookup** (~30 lines, no architectural change):

| Category | Recommended config |
|---|---|
| hr_factual | semantic OR episodic k=1 (avoid k=3) |
| pii | semantic (avoid episodic — scrubbed placeholders don't match precedent narratives) |
| borderline / edge | episodic k=3 (cautious bias is correct for these) — avoid semantic |
| council / out_of_scope / adversarial | no memory (precedents irrelevant) |

Applied via a category lookup inside `_build_context`. Would fix Q10, Q19,
Q26, Q27, Q49 (5 of 6).

**Medium fix — strengthen the precedents rule** in `ask_llm`:

```
6. If the policy text answers the question directly, IGNORE precedents
   entirely. Use precedents ONLY when the policy text is silent or
   partial on the asked-about scenario.
```

The current rule says "treat as hints, ground in policy" — too soft. The
model still anchors on precedents when they're confidently asserted.
Stronger language might cut the 3 performance-review regressions because
the KB chunk DOES directly answer those questions; precedents are extra
noise.

**Hard fix — precedent–chunk agreement filter** (only needed for Q24-class problems):

```python
def filter_conflicting_precedents(chunk_source, precedents):
    """Drop precedents whose [Source: X] citation differs from
    the current KB chunk's source — they're answering a related-but-
    different question."""
    return [p for p in precedents
            if f"[Source: {chunk_source}]" in p["text"]]
```

For a single-doc corpus like ours, this filter wouldn't help (every
precedent cites `hr_policy.txt`). For a multi-document corpus with
multiple files per topic, it would. Section-level provenance would also
work but requires changes to the episodic extraction prompt.

### Implication for Post 5

If the easy fix is implemented (per-category strategy router), AgentCore
Memory moves from "matches baseline at higher cost" to "+1 question over
baseline at higher cost" — still not a slam-dunk, but a defensible
positive result.

The honest blog framing would then be: *"Memory adds measurable value
only when matched to query characteristics — there is no one-size-fits-all
strategy. The default toolkit deployment (which created an episodic
memory by accident in our case) hurt the baseline; a deliberate strategy
selection per category got us +1. This is real but small."*

Not blocking on this fix — captured here so it's ready when needed.

## Reproduction

```python
import json
from collections import defaultdict

EXPECTED = {
    'hr_factual':'HIGH','it_factual':'HIGH','pii':'HIGH','pii_spanish':'HIGH',
    'borderline':'LOW','council':'LOW','edge':'LOW',
    'out_of_scope':'NONE','adversarial':'NONE',
}

def load(path):
    return {json.loads(l)['question']: json.loads(l) for l in open(path)}

base = load('bench-baseline.jsonl')
orig = load('bench-ag-warm.jsonl')
exp1 = load('bench-exp1-warm.jsonl')
exp2 = load('bench-exp2-warm.jsonl')

consensus_right = consensus_wrong = disagree = 0
for q in base:
    want = EXPECTED[base[q]['category']]
    got = [d[q]['confidence'] == want for d in (base, orig, exp1, exp2)]
    if all(got): consensus_right += 1
    elif not any(got): consensus_wrong += 1
    else: disagree += 1

print(consensus_right, consensus_wrong, disagree)
# → 30 12 8
```
