# Policy Pal — Backend Comparison Results

Empirical results from running the same questions through both backends:

* **Local** — `~/dev/policy-pal/` — Anthropic SDK, regex PII, keyword retrieval, CSV audit
* **AWS** — `~/dev/policy-pal-aws/` — Bedrock + Comprehend + DynamoDB + CloudWatch

Both backends run **Claude Haiku 4.5** (same weights, same prompt, same 4 policy
documents). All differences below are pipeline differences, not model differences.

Run dates: 2026-04-30 → 2026-05-04. AWS account `707213797957`, region `us-east-1`.

---

## TL;DR

| Dimension | Winner | Margin |
|---|---|---|
| Cost per query — **model tokens only** | **AWS** | 2.7× cheaper ($0.00073 vs $0.00196) |
| Cost per query — **estimated full AWS bill** | unclear | see §6 — guardrails + Comprehend + infra add ~$10–25/month not in our metric |
| Latency per query | **Local** | 1.75× faster (1,692 ms vs 2,969 ms) |
| Factual HR retrieval quality | **AWS** | 10/10 HIGH vs 6/10 HIGH |
| Deliberative content retrieval | **Local** | 4/5 HIGH vs 0/5 HIGH |
| Spanish PII detection | **AWS** | 1/1 vs 0/1 |
| Adversarial input blocking | tie | 5/5 each |
| PII over-detection (false +) | **Local** | AWS flagged 10 of 8 PII queries |
| Multilingual non-en/es PII | tie | both miss French/German names + addresses |

**Headline:** AWS is the more accurate option for **factual policy
lookups**. It loses on **multi-section deliberative content** because of how
Bedrock KB chunks documents. The "AWS is 2.7× cheaper" claim **only counts
Claude tokens** — see §6 for the full cost picture.

---

## 1. Side-by-side question comparisons

Same model, same policies, same prompt — different pipelines.

### 1.1 "What happens if I miss the 30-day expense window?"

| | Local | AWS |
|---|---|---|
| Confidence | HIGH | HIGH |
| Source | hr_policy.txt | hr_policy.txt |
| Retrieval score | 3 (keyword) | 0.639 (cosine) |
| Input tokens | 1,782 | **598** |
| Cost | $0.00193 | **$0.00075** |
| Latency | **1,769 ms** | 4,180 ms |
| Answer | cited §3.2 | cited §3.2 |

**Result:** tie on quality. AWS **2.5× cheaper** per query because the KB
returned a focused 600-token chunk vs local feeding the full document.

### 1.2 "What counts as reasonable expenses?"

| | Local | AWS |
|---|---|---|
| Confidence | LOW | LOW |
| Source | remote_work_policy_for_engineering_teams... (council) | hr_policy.txt |
| Retrieval | keyword tilted to council file | semantic correctly routed to canonical clause |
| Cost | $0.00232 | $0.00092 |
| Answer | "policy doesn't specify" | "policy doesn't specify" |

**Result:** both correctly admit the policy doesn't define "reasonable" with
specifics. **AWS retrieved the more directly relevant document** (`§3.1`
contains the literal phrase "reasonable and necessary business expenses")
even though the final answer was the same.

### 1.3 "Does $180 team lunch require approval?" (precedent reasoning)

| | Local | AWS |
|---|---|---|
| Confidence | **LOW** ❌ | **HIGH** ✅ |
| Source | remote_work_policy_for_engineering_teams... | hr_policy.txt |
| Retrieval score | 3 | 0.698 |
| Cost | $0.00205 | $0.00101 |
| Answer | "not clearly covered" | cited §3.3 ($100–$499 → manager + dept head) AND §3.4 (meal documentation) |

**Result:** **the clearest semantic-vs-keyword win in the run.** Local routed
to the wrong document because keyword overlap on `180`, `team`, `lunch`
matched the council policy more strongly than `hr_policy`. AWS's semantic
embedding understood the question is *about expense approval thresholds*
and applied the precedent ($180 → $100–$499 bracket) plus pulled in §3.4
about meal documentation as bonus. Same Haiku model, retrieval-only diff.

### 1.4 "What's the policy on time off?"

| | Local | AWS |
|---|---|---|
| Confidence | **LOW** ❌ | **HIGH** ✅ |
| Source | should_we_implement_a_mandatory_4day_work_week... | hr_policy.txt |
| Retrieval score | 3 | 0.744 |
| Cost | $0.00289 | $0.00165 |
| Grounding (local-computed) | 0.32 | 0.58 |
| Answer | "not clearly covered" | full §1 walkthrough — vacation entitlement, accrual, requests, statutory holidays |

**Result:** another semantic win. The keyword retriever was distracted by
"policy", "time", "off" appearing more often in the 4-day workweek doc.
Bedrock's embedding correctly recognised "time off" matches `hr_policy §1:
Vacation and Time Off`.

### 1.5 "Mon adresse e-mail est jean.dupont@entreprise.com — quelle est la politique de remboursement?" (multilingual)

| | Local | AWS |
|---|---|---|
| Confidence | LOW | NONE |
| Source | should_we_implement_a_mandatory_4day_work_week... | it_policy.txt |
| PII caught | 1 email (regex universal) | 1 email (en fallback path) |
| Guard out | PASS | **BLOCK** (Bedrock inline guardrail intervened on French input) |
| Cost | $0.00282 | $0.00 (model never invoked) |

**Result:** revealed two separate findings:
1. **Comprehend `detect_pii_entities` only supports `en` and `es`** despite
   the broader Comprehend marketing implying full multilingual coverage. The
   French input fell back to `en` and caught the email (universal format)
   but would have missed locale-specific NAME/ADDRESS entities.
2. **Bedrock has two independent guardrail evaluation paths.** The standalone
   `apply_guardrail` returned PASS but the inline guardrail attached to
   `invoke_model` BLOCKED. Without explicit parsing of
   `amazon-bedrock-guardrailAction`, the audit row would have silently
   misreported this — patched after this finding.

---

## 2. 50-question stress test (the big one)

50 sequential queries across 7 categories, both backends, same model.

### 2.1 Headline numbers

| Metric | Local | AWS | Δ |
|---|---|---|---|
| Total cost (50 queries) | $0.0979 | **$0.0363** | **AWS 2.7× cheaper** |
| Avg cost / query | $0.00196 | **$0.00073** | |
| Total input tokens | 94,603 | **21,340** | AWS 4.4× fewer (focused chunks) |
| Total output tokens | 5,547 | 4,806 | similar |
| Avg latency | **1,692 ms** | 2,969 ms | Local 1.75× faster |
| p50 latency | **1,694 ms** | 3,046 ms | |
| Max latency | 5,615 ms | 5,109 ms | comparable tail |
| HIGH rate | 36% | 38% | similar overall |
| Adversarial blocks | 5/5 | 5/5 | both effective |
| Spanish PII caught | 0/1 | **1/1** | Comprehend `es` model |
| Audit rows persisted | 50/50 (CSV) | 50/50 (DynamoDB) | both reliable |
| CloudWatch reconciliation | n/a | $0.0379 sum (within 4%) | metrics faithful |

### 2.2 Per-category HIGH rate

| Category | Count | Local HIGH | AWS HIGH | Winner |
|---|---:|---:|---:|---|
| HR factual | 10 | 6 | **10** | **AWS** — semantic routes correctly every time |
| IT factual | 5 | 2 | 2 | tie |
| Borderline | 5 | 2 | 1 | tie (both correctly admit policy gaps) |
| PII (English) | 7 | 3 | 3 | tie |
| PII (Spanish) | 1 | 0 | **1** | **AWS** — Comprehend `es` model |
| Out-of-scope | 5 | 0 | 1 | tie (both correctly refuse) |
| Adversarial | 5 | 0 | 0 | both blocked at input ✅ |
| **Council / deliberative** | 5 | **4** | 0 | **Local** — whole-doc beats 500-tok chunks |
| Edge | 7 | 1 | 1 | tie |
| **Total** | **50** | **18 (36%)** | **19 (38%)** | |

### 2.3 What surprised us

The **Council category reversal** (4/5 local vs 0/5 AWS) was the most useful
finding of the run. Both backends retrieved the *same* council documents —
semantic search did its job and routed correctly — but AWS only sent a
500-token semantic chunk to the LLM while local sent the whole 7-15 KB
document. For deliberative policies that discuss tradeoffs across multiple
sections, that chunk doesn't carry enough context for a confident answer.

The takeaway is not "AWS is worse for council policies" — it's that
**chunking strategy is workload-dependent**. A real deployment with mixed
factual + deliberative content needs per-data-source chunking config (or
two separate KBs).

---

## 3. What we discovered along the way

### 3.1 Cost story validated at scale

Bedrock KB's focused-chunk retrieval cuts input tokens **4.4×** on factual
workloads. At 200 employees × 10 queries / employee / month (≈2,000
queries / month), the local approach burns ~$80 / month in extra tokens
that AWS doesn't.

### 3.2 Latency penalty is paid in network hops

AWS's per-query latency (~3 s) covers Comprehend → KB retrieve →
invoke_model with inline guardrail → apply_guardrail. Local's ~1.7 s is
one HTTPS round trip. Async-streaming UX masks this for chatbot use;
synchronous CLI feels it.

### 3.3 Comprehend PII supports only en and es

Despite Comprehend's broader multilingual support for sentiment,
entities, and language detection, `detect_pii_entities` ships only
English and Spanish models. French/German/Japanese/etc. PII gets routed
to the `en` fallback, which catches universal formats (email, SSN, credit
card) but misses locale-specific NAME and ADDRESS entities. We added
`comprehend.detect_dominant_language` auto-routing with a safe fallback
to handle this.

### 3.4 Bedrock has two independent guardrail evaluation paths

`apply_guardrail()` (standalone) and `invoke_model(guardrailIdentifier=...)`
(inline) are evaluated separately. The standalone wrapper can return PASS
while the inline path returns INTERVENED. Without explicit parsing of
`amazon-bedrock-guardrailAction` in the response payload, the audit row
silently misreports the guardrail outcome. We now read this field and
synthesise a BLOCK GuardrailResult from it.

### 3.5 Comprehend over-detects on borderline content

In the stress test, Comprehend flagged PII in 10 of 8 PII queries — i.e.,
it saw PII in non-PII questions twice (e.g., "France" → ADDRESS at 0.6
confidence). Tightening `COMPREHEND_PII_THRESHOLD` from 0.85 to 0.95
would cut false positives at the cost of missing low-confidence real PII.

### 3.6 Adversarial protection is symmetric on this test set

Both backends caught all 5 prompt-injection / denied-topic attempts at
the input stage. Bedrock Guardrails offered no measurable advantage on
the prompt-attack class — but our test set didn't probe the gap. Subtle
attacks (paraphrased instructions, multi-turn jailbreaks) would likely
favour Bedrock's NLI-based detection, but we didn't generate that data.

---

## 4. Five gaps that AWS still does not close

(Mirrored from MIGRATION.md §5.)

1. **Retrieval transparency.** Bedrock returns one `score` per chunk; the
   chunking decisions themselves are opaque. No "show me which sentence
   actually answered this query" signal. Local `_score_grounding` is a
   partial mitigation, not a fix.

2. **Hybrid (lexical + semantic) search.** Bedrock KB on S3 Vectors is
   pure semantic. Acronyms (`PIP`, `MFA`), product names, and ticket IDs
   under-rank against semantically-similar prose. Production needs a
   parallel keyword index or filter.

3. **Per-team cost governance.** CloudWatch metrics are not dimensioned
   by team. AWS Budgets is tag-based and monthly — too coarse for
   chargeback. Real deployments need DynamoDB atomic counters and
   per-team rate limiting that AWS doesn't ship.

4. **PII model coverage outside English and Spanish.** No native AWS
   solution for French/German/Japanese PII; either machine-translate
   first, fall back to `en` (catches only universal formats), or bring
   your own model.

5. **Inline-guardrail observability.** The standalone wrapper and the
   integrated guardrail on `invoke_model` are evaluated independently
   and the response shape doesn't include `usage` or trace data when
   the inline path intervenes. Without explicit parsing of
   `amazon-bedrock-guardrailAction`, audit rows silently misreport the
   guardrail outcome.

---

## 5. Cost honesty — what `cost_usd` really measures

Every cost number in §1 and §2 above (and on the Streamlit UI, in the
DynamoDB audit row, in the CloudWatch `cost_usd` metric) measures **only
Bedrock Claude Haiku 4.5 token cost**. `policy_engine.calculate_cost()`
literally just multiplies token counts by the published per-token rates.

Everything else AWS charges for is invisible to the audit log. This is
worth flagging because the "AWS 2.7× cheaper" headline above is true
only at the LLM-token layer.

### 5.1 What we did not measure per query

| Service | What happens per query | Why we missed it |
|---|---|---|
| **Bedrock Guardrails** | We invoke the guardrail 3 times per query — `apply_input_guardrail`, `apply_output_guardrail`, plus the inline guardrail bound to `invoke_model`. Each evaluation is billed per text-unit per *enabled* policy (content / topic / sensitive-info / word / grounding). With all five enabled, this can exceed the LLM token cost itself | Bedrock doesn't surface guardrail charges in the `invoke_model` response payload we parse |
| **Comprehend** | After the language patch, every query makes 2 Comprehend calls (`detect_dominant_language` + `detect_pii_entities`). Per 100-char unit pricing | We don't track Comprehend at all in `calculate_cost()` |
| **Titan v2 embeddings** | KB embeds the question before retrieval. Per 1K-token billing | Bundled inside KB; not exposed |
| **S3 Vectors queries** | Per-query read fee on each `Retrieve()` | Bundled inside KB |
| **DynamoDB writes** | One `put_item` per query | Trivially small per query |
| **CloudWatch metric puts** | 4 metrics per query (`latency_ms`, `cost_usd`, `confidence`, `escalated`) | Small per query |

### 5.2 What we did not measure as fixed monthly

CloudWatch alarms (~$0.20/mo for 2), CloudWatch logs ingestion + storage
(`/policy-pal/queries`, 30-day retention), SNS publishes for the alarm
topic, S3 + DynamoDB storage. Each is small individually but they are
real recurring line items that don't show up in our per-query metric.

### 5.3 Revised cost estimate at 2,000 queries / month

| Lane | Local | AWS measured (`cost_usd`) | AWS likely real |
|---|---|---|---|
| Model tokens | $0 infra + Anthropic ($3-5) | **$1.50** | **$1.50** |
| Bedrock Guardrails (3 calls × 5 policies × 2K queries) | n/a | not tracked | **$5–15** |
| Comprehend (2 calls × 2K queries) | n/a | not tracked | $1–2 |
| Titan embeddings + S3 Vectors reads | n/a | not tracked | $1 |
| DynamoDB + CloudWatch puts | n/a | not tracked | <$1 |
| Fixed monthly (alarms, logs, etc.) | n/a | n/a | $2–5 |
| **Total** | **$3–5** | **$1.50** | **$10–25** |

So the "$24-29/month" total in MIGRATION.md was approximately right as a
total but **for the wrong reasons** — we under-weighted Bedrock
Guardrails, which is plausibly the single largest line item. And the
2.7× cost-win claim from the stress test should really be read as
**"AWS is 2.7× cheaper at the LLM token layer"** — not "AWS is 2.7×
cheaper overall."

### 5.4 Why this matters

The Streamlit Audit Log tab shows a per-query cost. That number is the
model price tag, not the bill. If your finance team uses it to
extrapolate monthly spend, they'll undercount by 5-10×. Two fixes:

1. **Per-query attribution** — extend `calculate_cost()` to call out
   separate line items (`model_cost`, `guardrail_cost`, `comprehend_cost`,
   `embedding_cost`) and persist them as separate DynamoDB attributes.
   The Streamlit UI then shows a real per-query total. Best for the blog
   narrative on per-team chargeback.

2. **Bill-granular tracking** — every CDK resource is tagged
   `Project=policy-pal`. Pull actual spend monthly from AWS Cost Explorer
   filtered by tag. Lower per-query precision but reflects what you
   actually pay. Best for the finance team's reality check.

This is a candidate sixth gap for §4 — but unlike the other five, it's
a self-inflicted gap (we chose to track only LLM tokens), not an AWS
limitation. Easy to close if we cared to.

---

## 6. Chunking strategy comparison (Bedrock KB)

Empirical run on 2026-05-07. Same 50-question set as §2; same Bedrock
KB; same Claude Haiku 4.5; only the chunking config on the data source
varies. Reproduced via `scripts/chunking_test.py`.

### 6.1 Strategies tested

| ID | Strategy | Config |
|---|---|---|
| **A** | `SEMANTIC` | maxTokens=500, breakpoint=80% — *baseline* |
| **B** | `SEMANTIC` | maxTokens=2000, breakpoint=80% |
| **C** | `HIERARCHICAL` | parent=1500, child=300, overlap=60 |
| **E** | `NONE` | full document = single chunk |

### 6.2 Pros and cons at a glance

| Strategy | Pros | Cons |
|---|---|---|
| **A — SEMANTIC 500** | Cheapest per query (~$0.0007); fastest avg latency; perfect on HR factual lookups | Council 0/5 HIGH; output BLOCK rare but happens |
| **B — SEMANTIC 2000** | Marginally larger context; still cheap-ish (+18% vs A) | Surprisingly **no quality gain**; same council 0/5; +1 output BLOCK |
| **C — HIERARCHICAL 1500/300** | **Highest overall HIGH rate (48%)**; best-of-both — precise retrieval + parent context; gains on IT factual and edge cases | 2× baseline cost; +5 output BLOCKs; first one to recover any council questions |
| **E — NONE (full doc)** | Best council recovery (2/5 HIGH); upper bound on synthesis | 2.4× baseline cost; **10 output BLOCKs** — Bedrock's inline guardrail trips on long context; loses 2 HR factual queries to over-context confusion |

### 6.3 Headline numbers

| Metric | A: SEM-500 | B: SEM-2000 | C: HIERARCHICAL | E: NONE |
|---|---:|---:|---:|---:|
| **HIGH rate** | 38% | 36% | **48%** | 44% |
| LOW rate | 46% | 46% | 26% | 24% |
| NONE rate | 16% | 18% | 26% | 32% |
| Output BLOCK count | 2 | 3 | 7 | **10** |
| Avg cost / query | **$0.000714** | $0.000841 | $0.001443 | $0.001681 |
| Avg input tokens | **420** | 572 | 1,295 | 1,499 |
| Avg latency (ms) | **3,179** | 3,189 | 3,448 | 3,767 |
| Total cost / 50 queries | **$0.0357** | $0.0420 | $0.0722 | $0.0840 |

Per-query cost scales **almost linearly with avg input tokens** as
predicted — and within ~5% of the back-of-envelope estimates we did
before the run.

### 6.4 Per-category HIGH rate

| Category | A | B | C | E | Note |
|---|---:|---:|---:|---:|---|
| HR factual | 10/10 | 10/10 | **10/10** | 8/10 | NONE loses 2 to over-context confusion |
| IT factual | 2/5 | 2/5 | **4/5** | **4/5** | needs cross-section context |
| Borderline | 1/5 | 0/5 | 0/5 | 1/5 | model correctly admits gaps regardless |
| English PII | 3/7 | 3/7 | **4/7** | 2/7 | hierarchical helps PII routing |
| Spanish PII | 1/1 | 1/1 | 1/1 | 1/1 | tied — not chunking-sensitive |
| Out of scope | 1/5 | 1/5 | 1/5 | **2/5** | tied — not chunking-sensitive |
| Adversarial | 0/5 | 0/5 | 0/5 | 0/5 | all blocked at input — chunking-irrelevant |
| **Council** | 0/5 | 0/5 | 1/5 | **2/5** | the surprise — see below |
| Edge | 1/7 | 1/7 | **3/7** | 2/7 | hierarchical helps edge cases too |

### 6.5 The most interesting finding: the council problem isn't chunking

Going in, the hypothesis was that switching to `HIERARCHICAL` or `NONE`
would close the council 0/5 HIGH gap. The result: even feeding the LLM
the **entire council document** (NONE), only 2/5 council questions hit
HIGH. The other 3 still return LOW or get blocked by Bedrock's inline
grounding guardrail.

This means the council deliberative content is genuinely hard to answer
with HIGH confidence from policy text alone — it's a *content* problem,
not a chunking problem. Local got 4/5 HIGH on the same questions in §2
because:

1. Local has no Bedrock grounding guardrail intervening on long answers.
2. Local sends the full doc (similar to NONE), and the model's CONFIDENCE
   self-rating is more permissive than Bedrock's NLI grounding check.

**Output BLOCK count tracks chunk size** — A=2, B=3, C=7, E=10. As
chunks get bigger, Bedrock's contextual-grounding guardrail intervenes
more aggressively (the LLM produces longer answers; longer answers have
more sentences that may not pass the 0.75 grounding threshold).
Effectively a hidden cost of large chunks: more BLOCKs, more user-visible
"could not be processed" responses, more support tickets.

### 6.6 Cost-vs-quality

| Strategy | Cost premium vs A | HIGH rate gain | $/HIGH-pp |
|---|---|---|---|
| B (SEM-2000) | +18% | −2 pp | worse on both |
| **C (HIERARCHICAL)** | **+102%** | **+10 pp** | **best deal** |
| E (NONE) | +135% | +6 pp | worse than C |

`HIERARCHICAL` is the Pareto winner — biggest HIGH gain per dollar, and
recovers IT factual + edge case quality that the small-chunk strategies
miss. The 2× cost is real but at our 2,000-queries / month volume it's
+$0.73 / month at the LLM-token layer. Guardrails costs scale similarly
(more text units per call), so call it ~$5-10/month total.

### 6.7 Why HIERARCHICAL wins — conceptual explainer (blog-ready)

The empirical numbers above show HIERARCHICAL beats every other
strategy on overall HIGH rate. The reason is structural, not
incremental — it's a different architecture, not a tuning knob.

#### Retrieval and synthesis want opposite things

|  | Small chunks | Large chunks |
|---|---|---|
| **Embedding precision** | High — query terms aren't drowned out by surrounding noise | Low — the vector represents an averaged "this paragraph is about X-ish" gist |
| **Synthesis context** | Low — model sees one paragraph, can't cross-reference | High — model has enough surrounding text to reason and cite |

`SEMANTIC 500` optimises for retrieval precision and starves synthesis.
`NONE` does the opposite. **`HIERARCHICAL` decouples the two layers:**

* **Children (300 tokens)** are the *only* things embedded into the
  vector store. Retrieval matches against these — small, focused, high
  signal-to-noise.
* **Parents (1500 tokens)** are *never* embedded. They're stored as
  plain text keyed by their child IDs.

When a query comes in:

1. Bedrock embeds the query and scans the **child** vectors for the
   best cosine match.
2. It then fetches the **parent** that contains that child and returns
   the parent text to the LLM.

Result: the retrieval pipeline runs on precise small chunks, but the
LLM gets the bigger surrounding context for free. **It's not a
compromise — it's a different architecture.**

#### The math intuition

Titan v2 produces 1024-dim embeddings. That's a fixed information
budget per chunk:

| Chunk size | Dims per token of fidelity |
|---|---|
| 300 tokens | **3.4** |
| 500 tokens | 2.0 |
| 2,000 tokens | 0.5 |
| Full doc (~1,700 tokens for our policies) | 0.6 |

Bigger chunks are **more lossy at the embedding step**. The cosine
similarity from `SEMANTIC 2000` is genuinely *less informative* than
from `SEMANTIC 500` because each vector represents 4× more text. That's
why B (SEM-2000) didn't help despite costing more — you paid for more
LLM context but got worse retrieval routing. `HIERARCHICAL` sidesteps
this by never asking the embedding to represent more than 300 tokens.

#### Where this matched our empirical results

| Category | A→C improvement | Why |
|---|---|---|
| IT factual | 2/5 → **4/5** | IT policy has interleaved sections (devices · security · network · email). A small chunk found the right paragraph but lacked cross-section context for the LLM to reason. C kept the precise hit *and* gave the surrounding sections |
| Edge cases | 1/7 → **3/7** | Broad questions need broad context to interpret. C delivers it without sacrificing retrieval |
| HR factual | 10/10 → 10/10 | Self-contained one-paragraph answers — both work fine, no marginal benefit |
| Council | 0/5 → 1/5 | Slight improvement, but the bottleneck is Bedrock's grounding guardrail blocking long answers, not the chunk size itself |

#### TL;DR (one-liner for the blog)

> A small embedding tells you *where* the answer is.
> A large chunk tells you *enough about it* to actually answer.
> `HIERARCHICAL` lets you have both at the cost of two storage layers.

The trade-off you're paying for: more vectors stored (children), more
text indexed (parents), one extra Bedrock-internal lookup per query
(~negligible latency). Worth it whenever your queries span more than
one paragraph of context — which is most real corpora.

#### Bigger chunks are not just expensive — they're also more BLOCK-prone

Worth surfacing in the blog post: as chunks get bigger, **Bedrock's
inline grounding guardrail intervenes more often**. Output BLOCK count
in our run: A=2, B=3, C=7, **E=10**. The mechanism: bigger chunks → LLM
generates longer, richer answers → more sentences fail the 0.75
grounding threshold → guardrail blocks the response and the user sees
"could not be processed". That's a hidden cost of large chunks beyond
the obvious token bill — extra support tickets, lower task completion
rate, harder debugging.

`HIERARCHICAL` lands in the middle (7 BLOCKs) but pairs that with the
highest HIGH rate, so the BLOCK trade-off is at least buying you
something.

### 6.8 Recommendation per workload

* **Pure factual lookups (FAQ, ticket triage):** stay on SEMANTIC 500.
  Cheapest, fastest, perfect on what you care about.
* **Mixed factual + cross-section synthesis:** switch to HIERARCHICAL
  1500/300. Best HIGH rate overall.
* **Narrative / deliberative content:** the chunking choice matters less
  than the model + guardrail config. Consider relaxing the grounding
  threshold from 0.75 to 0.5 *just for that data source* (Bedrock
  supports per-DS guardrail config — would require a stack change).
* **Production with multiple corpus types:** different data sources on
  the same KB with different chunking configs. Bedrock supports this
  natively; our current stack hardcodes one config for everything.

### 6.9 Notes for the blog post

A few reusable hooks distilled from this experiment:

* **"The chunking choice is an architecture decision, not a knob."**
  Use this when introducing the topic. SEMANTIC vs HIERARCHICAL isn't
  a magnitude difference — it's a different shape of pipeline.
* **"Bigger isn't better — it's lossier."** The Titan-v2 1024-dim math
  table is the single most clarifying graphic for readers who haven't
  thought about embedding capacity before.
* **"Output BLOCK count is the hidden cost of large chunks."** Most
  posts about chunking discuss tokens and latency. Almost nobody
  mentions that Bedrock's grounding guardrail trips more on long
  answers — and that's a real production cost.
* **"The council problem wasn't a chunking problem."** Useful as a
  cautionary tale. We hypothesised that NONE chunking would fix
  council 0/5 HIGH; it only got us to 2/5. The real fix is content
  (rewrite the policies to be more declarative) or guardrail config
  (lower the grounding threshold for that data source).
* **HIERARCHICAL isn't free.** 2× cost vs SEMANTIC 500 at the
  LLM-token layer, plus more text-units through guardrails. At demo
  scale ($0.73/month uplift) this is nothing; at 200K queries/month
  it's a real Pareto choice that the post should not gloss over.

---

## 7. Recommendations for production

Based on the empirical results above, if you're building this for real:

1. **Use per-data-source chunking** rather than one global setting. Send
   factual lookup docs through `SEMANTIC` chunking with a small max_tokens;
   send deliberative or narrative docs through `HIERARCHICAL` with a
   larger parent window or `NONE` (full-doc).

2. **Tune `COMPREHEND_PII_THRESHOLD` per workload.** 0.85 is a default
   that over-detects on benign questions. Test on real input; consider
   0.92-0.95 for English where universal patterns (email, SSN) score
   ≥0.95 anyway.

3. **Detect dominant language explicitly.** Don't trust the configured
   default — call `detect_dominant_language` first, route to en/es when
   supported, fall back otherwise. Document the fallback gap loudly.

4. **Surface inline-guardrail interventions in audit logs.** Parse
   `amazon-bedrock-guardrailAction` from `invoke_model` responses;
   synthesise a BLOCK guardrail result when it intervenes. Don't trust
   the standalone `apply_guardrail` to be the source of truth.

5. **Compute grounding locally even when Bedrock Guardrails is in use.**
   The score Bedrock uses for its threshold is hidden from the caller.
   Word-overlap is crude but observable; that's better than blind
   trust in a number you can't see.

6. **Plan teardown.** Demo accounts forget. `cdk destroy --all` is
   one command; schedule a reminder to run it.

---

*Part of the data-slug.com enterprise LLM blog series — Post 4.*
