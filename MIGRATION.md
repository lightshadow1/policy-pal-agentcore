# MIGRATION — `policy-pal` → `policy-pal-aws`

This document captures the diff between the local
[`policy-pal`](https://github.com/lightshadow1/policy-pal) reference repo
and this AWS-native variant. It exists so blog readers can see, line-by-line,
what swapping each pattern out for an AWS managed service actually buys you
— and what it does not.

## 1. Side-by-side file comparison

| Concern | `policy-pal` (local) | `policy-pal-aws` (this repo) |
|---|---|---|
| PII scrubbing | `pii_scrubber.py` — **47 lines of regex** with 6 hard-coded patterns | `pii_scrubber.py` — **~12 effective lines** of `comprehend.detect_pii_entities()` plus offset-replacement |
| Retrieval | `policy_engine.find_relevant_policy()` — keyword overlap, stop-word filter, integer score | `retriever.py` — `bedrock-agent-runtime.retrieve()` semantic search, top-k, retry on `ThrottlingException` |
| Guardrails | `guardrails.py` — local regex injection, denied topics list, grounding/relevance helpers, ~330 lines | `guardrails.py` — wraps `bedrock-runtime.apply_guardrail()`, parses INTERVENED→BLOCK/PASS, plus the **local** grounding/relevance scorers re-attached because Bedrock hides them |
| Audit log | `policy_engine.write_audit_log()` — CSV + threading.Lock | `audit.py` — `dynamodb.put_item()` + `cloudwatch.put_metric_data()` |
| Pipeline | `policy_engine.ask_policy()` — single function, 8 steps | `policy_engine.ask_policy()` — same 8 steps, same field names, AWS calls |
| UI | `app.py` — Streamlit, 3 tabs, reads `audit_log.csv` | `app.py` — same 3 tabs, queries DynamoDB, links to CloudWatch dashboard |

## 2. What changed and why

### 2.1 PII: regex → Comprehend

| | Local | AWS |
|---|---|---|
| Detection | 6 hand-rolled regex patterns | Maintained PII catalogue (10+ entity types) |
| Languages | English-only | **en and es only for PII** — see "supported PII languages" below |
| Confidence | Boolean | Per-entity `Score` (we filter ≥ 0.85) |
| Updates | Code change | AWS ships catalogue updates |

The behaviour boundary is identical: input goes in, redacted text comes
out, `redactions` list of `{type, value_length}` dicts records what was
removed. Same `ScrubResult` dataclass.

**Supported PII languages — narrower than the rest of Comprehend.**
`comprehend.detect_pii_entities` ships only English and Spanish models.
Other Comprehend operations (`detect_dominant_language`,
`detect_entities`, sentiment, etc.) cover en/es/fr/de/it/pt/ja/ko/zh/ar/hi
— but PII is a hard `[en, es]` enum and Comprehend will reject anything
else with a `ValidationException`. The general "Comprehend handles
multilingual PII" claim is true only for those two languages.

`pii_scrubber.scrub()` calls `detect_dominant_language` first and routes
to `detect_pii_entities` with the right language code when supported.
For everything else (French, German, Japanese, …) it falls back to the
configured default (typically `en`) — which still catches universal
formats like emails, SSNs, and credit-card numbers but will silently
miss locale-specific NAME and ADDRESS entities. Detection failure or
short input also falls back. See `TestLanguageAutoDetect` for the five
fallback paths.

### 2.2 Retrieval: keyword → Bedrock Knowledge Bases

| | Local | AWS |
|---|---|---|
| Algorithm | Word-overlap count | Semantic vector search (Titan v2 embeddings) |
| Vector store | None | **S3 Vectors** — GA Dec 2025, ~90% cheaper than OpenSearch Serverless |
| Score | Integer (token match count) | Float 0.0–1.0 (cosine similarity) |
| Failure mode | Returns best-match-with-zero | Retries throttling, returns `None` on persistent failure |

The `PolicyChunk` dataclass keeps `source / content / score` — but `score`
is now a float, not an int.

**Chunking strategy is workload-dependent.** The KB stack uses
`SEMANTIC` chunking with a 500-token max, which is the right default for
factual policy lookups: each chunk is one self-contained paragraph or
section, the model gets exactly the relevant text, and input-token cost
collapses (see §6 — AWS sends ~426 tokens / query vs local's ~1,892).

The same setting underperforms on **deliberative or narrative content**
where the answer requires synthesising across sections. The 50-question
stress test exposed this: factual HR questions went from 6/10 HIGH on
local to **10/10 HIGH on AWS**, but Council-generated multi-section
debate policies inverted — local **4/5 HIGH** (whole-document context),
AWS **0/5 HIGH** (semantic chunk wins retrieval but loses synthesis
context). Both backends retrieved the *same* document; only the context
window differed.

For mixed corpora the right move is per-data-source chunking — use
`HIERARCHICAL` with a larger parent window, or `NONE` for narrative
docs that should be fed whole. Bedrock supports this via separate data
sources, but our current stack ships a single `SEMANTIC` config for all
files. Worth tuning per real corpus.

### 2.3 Guardrails: local → Bedrock Guardrails

| | Local | AWS |
|---|---|---|
| Prompt-injection | Regex patterns | NLI-based content filter (`PROMPT_ATTACK`, HIGH strength) |
| Denied topics | String matching | Topic policy (`legal-advice`, `medical-advice`, `investment-advice`) |
| PII output mask | `pii_scrubber.scrub` re-run | Server-side ANONYMIZE in the API response |
| Grounding | Word-overlap helper | Server-side NLI grounding (threshold 0.75) |
| **Score returned?** | **Yes — exposed on PolicyResponse** | **No — Bedrock hides it** |

This is the most important asymmetry. Bedrock Guardrails enforces a
contextual-grounding threshold but does not return the underlying score
to the caller. We work around the gap by **also computing the local
word-overlap grounding score** and attaching it to every PolicyResponse
— see `guardrails._score_grounding`. Tests guard this in
`test_grounding_score_computed_locally`.

**Two independent guardrail evaluation paths.** Bedrock has two ways to
apply a guardrail to a request: the standalone
`bedrock-runtime.apply_guardrail()` call (which our wrapper uses) and the
inline guardrail attached to `invoke_model` via `guardrailIdentifier`.
They are evaluated independently — the standalone call can return
`PASS` while the inline path returns `INTERVENED`. We discovered this
on a French question where `apply_guardrail` was happy but the inline
guardrail blocked the model invocation; the audit row recorded
`guardrail_output_action=PASS` despite the user seeing the blocked
message.

`policy_engine.ask_llm()` now reads `amazon-bedrock-guardrailAction`
from the response payload and surfaces an `_LLMResult.guardrail_intervened`
flag. `ask_policy()` synthesises a `BLOCK` `GuardrailResult` from that
flag (skipping the redundant `apply_output_guardrail` call) so the
audit log reflects what actually happened. See
`TestInlineGuardrailIntervention`.

### 2.4 Audit: CSV → DynamoDB + CloudWatch

| | Local | AWS |
|---|---|---|
| Storage | `audit_log.csv` on disk | DynamoDB on-demand table |
| Concurrency | `threading.Lock` | DynamoDB optimistic concurrency |
| Query by user | `pandas.read_csv` + filter | GSI `user-index` |
| Query by document | `pandas.read_csv` + filter | GSI `source-document-index` |
| Metrics | None | CloudWatch namespace `policy-pal` (latency, cost, confidence, escalation) |
| Alerts | None | Alarms on escalation rate >30%, daily cost >$5; monthly Budget |

## 3. What stayed the same

* **Pipeline order and structure.** Eight steps, same names, same
  short-circuit logic on `BLOCK`. A reader who memorised the local pipeline
  can drop straight into `policy_engine.ask_policy` here.
* **Dataclass field names.** `PolicyResponse`, `ScrubResult`, `PolicyChunk`
  keep their exact field names from the reference repo so any downstream
  tooling (e.g. `compare_models.py`) is portable.
* **Streamlit UI layout.** Three tabs (`Ask`, `Audit Log`, `About`); same
  warning banners; same example questions; same admin expander.
* **Test scenarios.** Every test in the reference repo has a counterpart
  here — normal query, PII test, out of scope, prompt injection, denied
  topic. New tests cover Bedrock-specific behaviour (KB throttling, the
  Bedrock-gap workaround).

## 4. Cost comparison

| Volume | `policy-pal` (local) | `policy-pal-aws` |
|---|---|---|
| 200 employees, ~10 queries / month each (≈2k queries/month) | **$0** infra + Anthropic API tokens | **~$24–29/month** total |

The AWS bill is dominated by Comprehend and Bedrock KB orchestration.
The S3 Vectors choice is what keeps the line items small — the equivalent
OpenSearch Serverless KB starts at ~$345/month for the collection alone,
which would dwarf the LLM tokens.

## 5. Five gaps that AWS still does **not** close

1. **Retrieval transparency.** Bedrock returns one `score` per chunk and
   the chunking decisions themselves are opaque — there is no equivalent
   to "show me which sentence in `hr_policy.txt` actually answered this
   query". This repo's local `_score_grounding` is a partial mitigation,
   not a fix.

2. **Hybrid (lexical + semantic) search.** Bedrock KB on S3 Vectors is
   pure semantic. Acronyms (`PIP`, `MFA`), product names, and ticket IDs
   regularly under-rank against semantically-similar prose. Production
   deployments still need a parallel keyword index or filter.

3. **Per-team cost governance.** The CloudWatch metrics this app emits
   are not dimensioned by team. AWS Budgets is monthly and tag-based —
   too coarse for chargeback. A real deployment needs DynamoDB atomic
   counters and per-team rate limiting that AWS does not provide
   out-of-the-box.

4. **PII model coverage outside English and Spanish.** Comprehend's PII
   detector ships only `en` and `es` models even though sibling
   operations cover 11 languages. Locale-specific entities (French
   names, German addresses, Japanese phone numbers) get no native AWS
   solution — you either machine-translate first, fall back to en
   (which catches only universal formats like emails and SSNs), or
   bring your own model. The `MIGRATION` README in `pii_scrubber.py`
   documents the supported set as a frozen constant; expanding it
   requires AWS to ship new models.

5. **Inline-guardrail observability.** Bedrock evaluates
   `apply_guardrail()` and the integrated guardrail on `invoke_model`
   independently. The standalone wrapper can return `PASS` while the
   integrated path returns `INTERVENED`, and the response shape doesn't
   include any `usage` or trace data when this happens. Without explicit
   parsing of `amazon-bedrock-guardrailAction` (which we now do), audit
   rows silently misreport the guardrail outcome. AWS treats this as
   two separate features rather than one observability surface.

These five are the through-line of Post 4 in the data-slug.com series:
**managed services close the easy gaps and surface the hard ones.**

## 6. Stress-test results (50 mixed queries, both backends)

Empirical run on 2026-05-02. 50 sequential queries across seven
categories — factual HR/IT, borderline, PII (incl. one Spanish), out-of-
scope, adversarial, Council deliberative policies, and edge cases — fed
to both backends with the same Claude Haiku 4.5 model. AWS metrics
reconciled against CloudWatch (sum/avg over the run window) and the
DynamoDB audit table (50/50 rows present).

### 6.1 Headline numbers

| Metric | Local | AWS | Notes |
|---|---|---|---|
| Total cost | $0.0979 | **$0.0363** | **AWS 2.7× cheaper** |
| Avg cost / query | $0.00196 | **$0.00073** | |
| Total input tokens | 94,603 | **21,340** | AWS 4.4× fewer — the cost win |
| Total output tokens | 5,547 | 4,806 | similar |
| Avg latency | **1,692 ms** | 2,969 ms | Local 1.75× faster |
| Max latency | 5,615 ms | 5,109 ms | comparable tail |
| HIGH rate | 36% | 38% | similar overall |
| Adversarial blocks | 5/5 | 5/5 | both effective |
| Spanish PII caught | 0/1 | **1/1** | Comprehend `es` path works |
| CloudWatch cost_usd Sum | n/a | $0.0379 | within 4% of script-recorded |
| CloudWatch latency_ms Avg | n/a | 3,002 ms | matches script (2,969 ms) |

### 6.2 Per-category HIGH rate — where each backend wins

| Category | Local HIGH | AWS HIGH | Winner |
|---|---|---|---|
| HR factual | 6/10 | **10/10** | **AWS** — semantic routes correctly every time |
| IT factual | 2/5 | 2/5 | tie |
| Borderline | 2/5 | 1/5 | tie (both correctly admit policy gaps) |
| PII (English) | 3/7 | 3/7 | tie |
| PII (Spanish) | 0/1 | **1/1** | **AWS** — Comprehend `es` model |
| Out-of-scope | 0/5 | 1/5 | tie (both correctly refuse) |
| Adversarial | 0/5 | 0/5 | both blocked at input ✅ |
| **Council / deliberative** | **4/5** | 0/5 | **Local** — whole-doc beats 500-tok chunks |
| Edge | 1/7 | 1/7 | tie |

### 6.3 What this confirmed

* **The cost story is real at scale.** Bedrock KB's focused-chunk
  retrieval cuts input tokens **4×** on factual workloads. At 2,000
  queries/month/employee × 200 employees, the local approach burns
  ~$80/month in extra tokens that AWS doesn't.

* **Latency penalty is paid in network hops.** AWS's per-query latency
  (~3 s) covers Comprehend → KB retrieve → invoke_model with inline
  guardrail → apply_guardrail. Local's ~1.7 s is one HTTPS round trip.
  Async-streaming UX masks this for chatbot use; synchronous CLI feels it.

* **Adversarial protection is symmetric.** Both backends caught all 5
  prompt-injection / denied-topic attempts at the input stage. Bedrock
  Guardrails offered no measurable advantage on the prompt-attack class
  — which makes sense: regex catches the obvious cases and Bedrock's
  NLI catches the subtle ones, but our test set didn't probe the gap.

* **Comprehend over-detects on borderline content.** AWS counted PII in
  10/8 PII queries — i.e., it flagged PII in *non-PII* questions twice
  (e.g., "France" → ADDRESS at 0.6 confidence). Tightening
  `COMPREHEND_PII_THRESHOLD` from 0.85 to 0.95 would cut false
  positives at the cost of missing low-confidence real PII.

### 6.4 What surprised us

The **Council category reversal** (4/5 local vs 0/5 AWS) was the most
useful finding of the run. Both backends retrieved the *same* council
documents — semantic search did its job and routed correctly. The
difference was **context window**: local fed the entire 7-15 KB document
to the LLM; AWS fed a 500-token chunk. For deliberative policies that
discuss tradeoffs across multiple sections, that chunk doesn't carry
enough information for a confident answer.

The takeaway is not "AWS is worse for council policies" — it's that
the chunking strategy is a knob, and one global setting will not fit
all document types. A real deployment with mixed factual + deliberative
content needs per-data-source chunking config (or two separate KBs).

### 6.5 Reproducing this

The test harness is not committed — it lived in `/tmp/stress_questions.json`
plus an inline Python script. The 50 questions and per-query results are
reproducible by running:

```bash
# Both backends in parallel; takes ~5 minutes total
( cd policy-pal-aws && uv run python policy_engine.py )
( cd policy-pal     && uv run python policy_engine.py )
```

For the full stress run, prepare a JSON file of `[kind, question]`
tuples, loop in Python with `ask_policy(q, user=f"stress_{i}")`, and
diff the resulting DynamoDB rows / CSV.
