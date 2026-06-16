# A framework for enterprise AI adoption

This repo is the final step in a 5-post series demonstrating a repeatable
methodology for taking AI applications from laptop prototype to managed
enterprise deployment. The work across `policy-pal`, `policy-pal-aws`,
and `policy-pal-agentcore` isn't really about policy assistants — it's
about the *framework* that produced them.

## The methodology

1. **Start small, port up.** Don't start with the cloud. Build the
   simplest thing that works (`policy-pal`: regex PII, keyword
   retrieval, CSV audit, Anthropic SDK on a laptop). Prove the pipeline
   shape works before introducing infrastructure.

2. **Lock the pipeline shape first.** Identical dataclasses, identical
   orchestration order, identical response fields. Across all three
   repos, `PolicyResponse` has the same 19 fields, `ask_policy` has the
   same signature, the 8 pipeline steps run in the same order. Only the
   *components* vary.

3. **Build the measurement harness before any conversion.**
   `scripts/stress_test.py` (50 questions across 9 categories) and
   `scripts/benchmark.py` (latency / cost / confidence / precedent count
   per query) existed before any AWS conversion happened. That's what
   made every comparison honest. Without it, marketing claims fill the
   vacuum.

4. **Convert one component at a time.** PII (regex → Comprehend) →
   retrieval (keyword overlap → Bedrock KB) → guardrails (none → Bedrock
   Guardrails) → audit (CSV → DynamoDB) → observability (none →
   CloudWatch) → deployment (Streamlit local → AgentCore Runtime). At
   each step, run the stress suite against the previous and current
   versions side-by-side.

5. **Measure each step against the previous baseline, not an
   idealized target.** "We got 72% correct on the 50-question stress
   suite" is more useful than "we should be at 95%". The latter
   compares against a fiction; the former compares against what
   shipped yesterday.

6. **Be honest about what each step actually buys you.** If quality
   didn't improve, say so. If cost went up, surface it. If a feature
   marketed as a quality win didn't deliver, document the experiments
   that proved it didn't. (See `docs/benchmarks/`.)

## Where the value actually lands

The five enterprise patterns we wired up in Post 2 became the spine of
the comparison. Looking back across all 50 questions and 4 configs, the
*AI-quality* benefits are modest — the pipeline answers 72% of stress
questions correctly in the baseline, and no AWS conversion or Memory
configuration improved that share. But the non-AI benefits are real and
underrated:

| Axis | Where the value lives | Visible to whom |
|---|---|---|
| **Compliance / audit** | Comprehend PII (multilingual, scored), Bedrock Guardrails (prompt-attack defense), DynamoDB + KMS (immutable, IAM-scoped, queryable), CloudTrail (every API), retention policies (CFN-managed) | Legal, Security, GRC |
| **Operational reduction** | Don't build the embedding pipeline, the PII regex layer, the guardrail rule engine, the auth layer, the auto-scaling, the OTel infrastructure, the CloudWatch dashboards | Infra, SRE, "the one DevOps person" |
| **Procurement / integration** | One vendor, one bill, existing AWS SSO/IAM/VPC/KMS, existing AWS DPA, existing tag-based cost allocation, no new vendor onboarding | Finance, Legal, IT |
| **Risk reduction** | AWS SLA covers it, patching/updates handled, smaller custom-code attack surface, audit-ready by default | Security, Risk, Executive |
| **Iteration velocity** | Managed components let small teams ship; full pipeline ports cleanly to new domains in hours, not weeks | Engineering management |

None of these are "AI" benefits. None show up in a confidence-share
chart. All of them are the actual reason enterprises adopt managed AI
stacks. The framework's contribution is *separating* the AI question
from the operational question, so each can be evaluated honestly.

## What the framework deliberately does NOT prove

- That AI quality improves with each step. **It didn't** — same 72% baseline correctness throughout.
- That cost goes down. **It went up** — by 21% for the best memory config, 150% for the worst.
- That latency improves. **It got worse** — +250 to +560ms across configs.
- That managed AI is "smarter". The episodic memory experiment showed memory traded one failure mode for another; semantic structured writes marginally helped on PII but hurt on edge cases.

These are honest negative results, and the framework's discipline made
them legible. Without the per-category correctness analysis, the "+1
HIGH on the semantic config" would have read as a win. With it, the +1
was clearly a wash with a -1 elsewhere.

## What's transferable

The methodology works for any local-to-cloud AI adoption:

- **Same pipeline shape, swappable components.** `pii_scrubber.py`,
  `retriever.py`, `guardrails.py`, `audit.py` are interchangeable
  boundaries. Replace one at a time; measure.
- **Measurement before conversion.** Build the stress harness against
  the local reference. Use it to A/B every backend swap.
- **Per-category expected outcomes.** A flat "% HIGH" metric averages
  away the signal. Per-category accuracy makes regressions visible.
- **Honest negative results in the docs.** `correctness-analysis.md` +
  `question-level-analysis.md` are templates for documenting "we ran
  the experiment, here's what didn't work, here's what to fix or not
  fix". Future maintainers (or blog readers) get the full story, not a
  rosy summary.

## Sibling repos in this series

- [`policy-pal`](https://github.com/lightshadow1/policy-pal) — the
  laptop reference. 90 lines of regex, keyword retrieval, CSV file.
  No AWS. Sets the pipeline shape.
- [`policy-pal-infra`](../policy-pal-infra) — CDK for the four AWS
  backends. Reproducible deploy.
- [`policy-pal-aws`](../policy-pal-aws) — the enterprise port. Same
  pipeline, AWS-native components. The "before" baseline for this
  repo.
- [`policy-pal-agentcore`](.) — *this repo*. Managed deployment via
  AgentCore Runtime + Memory + Observability. The final step.
- [`council`](../council) — orthogonal: multi-agent deliberation
  producing the deliberative policies that land in this corpus.

## Headline takeaway

> Enterprise AI adoption is not primarily an AI decision. The
> conversion framework demonstrated here keeps the AI quality
> *constant* (same 72% on a 50-question stress suite) while shifting
> compliance, operations, procurement, and risk onto managed services.
> The data shows AI quality didn't improve — and that's fine.
> Compliance and ops were the real reasons to do this, and they were
> won non-obviously, behind the scenes, in places that don't show up
> in a confidence-share chart.
>
> The methodology — small first, lock the pipeline shape, build the
> harness before conversion, measure each step honestly, document
> negative results — generalizes to any local-to-cloud AI adoption.
> Quality flatlined; everything else got better.
