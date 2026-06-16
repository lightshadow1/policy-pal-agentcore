"""app.py — Streamlit UI (AWS-native variant of policy-pal/app.py).

Three tabs (same layout as the reference repo):
    1. Ask        — employee Q&A
    2. Audit Log  — DynamoDB-backed compliance view (was CSV in policy-pal)
    3. About      — explains the patterns and links to the AWS dashboard
"""

from __future__ import annotations

import logging
import os
from decimal import Decimal

import pandas as pd
import streamlit as st

from audit import query_audit_log
from policy_client import ask
from retriever import sync_data_source

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s — %(message)s",
)

AWS_REGION = os.getenv("AWS_REGION", "us-east-1")
KB_ID = os.getenv("BEDROCK_KB_ID", "")
GUARDRAIL_ID = os.getenv("BEDROCK_GUARDRAIL_ID", "")
GUARDRAIL_VERSION = os.getenv("BEDROCK_GUARDRAIL_VERSION", "1")
TABLE_NAME = os.getenv("DYNAMODB_AUDIT_TABLE", "policy-pal-audit-log")
APP_NAME = "policy-pal"

DASHBOARD_URL = (
    f"https://{AWS_REGION}.console.aws.amazon.com/cloudwatch/"
    f"home?region={AWS_REGION}#dashboards:name={APP_NAME}-dashboard"
)

st.set_page_config(page_title="Policy Pal (AWS)", page_icon="☁️", layout="wide")

# ── Sidebar ───────────────────────────────────────────────────────────────────
with st.sidebar:
    st.title("☁️ Policy Pal — AWS")
    st.caption("Bedrock KB + Guardrails + DynamoDB. Demo.")
    st.divider()

    st.subheader("Stack outputs")
    st.markdown(f"**KB:** `{KB_ID or '(unset)'}`")
    st.markdown(f"**Guardrail:** `{GUARDRAIL_ID or '(unset)'}` v{GUARDRAIL_VERSION}")
    st.markdown(f"**Audit table:** `{TABLE_NAME}`")
    st.markdown(f"**Region:** `{AWS_REGION}`")

    st.divider()
    st.markdown(f"[📊 Open CloudWatch dashboard]({DASHBOARD_URL})")

    if st.button("🔄 Sync KB from S3"):
        try:
            job_id = sync_data_source()
            st.success(f"Ingestion job started: {job_id}")
        except Exception as exc:
            st.error(f"Sync failed: {exc}")

    st.divider()
    st.caption("Enterprise patterns:")
    st.markdown("""
- 🔒 PII via Comprehend
- 📚 Retrieval via Bedrock KB
- 🛡️ Bedrock Guardrails (input + output)
- 🎯 Confidence + local grounding score
- 📋 DynamoDB + CloudWatch audit
    """)

# ── Tabs ──────────────────────────────────────────────────────────────────────
tab1, tab2, tab3 = st.tabs(["💬 Ask a Question", "📋 Audit Log", "ℹ️ About"])

# ── Tab 1: Q&A ────────────────────────────────────────────────────────────────
with tab1:
    st.header("Ask a Policy Question")
    st.caption(
        "Questions are screened by Comprehend for PII before reaching the model."
    )

    user = st.text_input("Your name or employee ID", value="employee_1")
    question = st.text_area(
        "Your question",
        placeholder="e.g. How many vacation days do I get?",
        height=100,
    )

    if st.button("Ask", type="primary"):
        if not question.strip():
            st.warning("Please enter a question.")
        elif not KB_ID:
            st.error(
                "BEDROCK_KB_ID is not set. Run `cdk deploy` and copy the "
                "KnowledgeBaseId output into your .env."
            )
        else:
            with st.spinner("Checking policies..."):
                result = ask(question, user)

            st.divider()

            if result["guardrail_input_action"] == "BLOCK":
                st.error(
                    f"🛡️ **Request blocked by guardrail**\n\n"
                    f"{result['answer']}\n\n"
                    f"*Policy triggered: `{result['guardrail_reason']}`*"
                )
                st.caption(f"Request ID: `{result['request_id']}`")
            else:
                if result["pii_removed"]:
                    st.warning(
                        f"⚠️ **PII detected and removed before processing:** "
                        f"{result['pii_summary']}\n\n"
                        "Original question retained for audit; the model never saw it."
                    )

                if result["guardrail_output_action"] == "WARN":
                    st.warning(
                        f"⚠️ **Guardrail warning:** {result['guardrail_reason']}\n\n"
                        "Verify with HR or IT before acting."
                    )

                conf_col, src_col, esc_col = st.columns(3)
                with conf_col:
                    if result["confidence"] == "HIGH":
                        st.success("🎯 Confidence: HIGH")
                    elif result["confidence"] == "LOW":
                        st.warning("⚠️ Confidence: LOW")
                    else:
                        st.error("❌ Confidence: NONE")
                    if result["confidence_reason"]:
                        st.caption(result["confidence_reason"])
                with src_col:
                    if result["source"] and result["source"] != "none":
                        st.info(
                            f"📄 Source: `{result['source']}` "
                            f"(score: {result['retrieval_score']:.2f})"
                        )
                    else:
                        st.info("📄 Source: No matching document")
                with esc_col:
                    if result["escalate"]:
                        st.error("🙋 Recommend: Contact HR/IT")
                    else:
                        st.success("✅ Answered from policy")

                if result["grounding_score"] is not None:
                    with st.expander("🔍 Guardrail & observability details"):
                        sc1, sc2, sc3, sc4 = st.columns(4)
                        with sc1:
                            st.metric(
                                "Grounding (local)",
                                f"{result['grounding_score']:.0%}",
                                help=(
                                    "Local computation. Bedrock Guardrails enforces "
                                    "its own grounding threshold (0.75) but does not "
                                    "return the score back to the caller."
                                ),
                            )
                        with sc2:
                            rv = result["relevance_score"]
                            st.metric(
                                "Relevance (local)",
                                f"{rv:.0%}" if rv is not None else "N/A",
                            )
                        with sc3:
                            st.metric("Latency", f"{result['latency_ms']:.0f} ms")
                        with sc4:
                            st.metric("Cost", f"${result['cost_usd']:.5f}")
                        st.caption(
                            f"Request ID: `{result['request_id']}` · "
                            f"Tokens: {result['input_tokens']} in / "
                            f"{result['output_tokens']} out"
                        )

                st.subheader("Answer")
                st.markdown(result["answer"])

                if result["confidence"] == "LOW":
                    st.caption(
                        "**Note:** Low confidence — confirm with HR or IT directly."
                    )

# ── Tab 2: Audit Log ──────────────────────────────────────────────────────────
with tab2:
    st.header("Audit Log")
    st.caption(
        "Backed by DynamoDB; metrics published to CloudWatch namespace "
        "`policy-pal`. Click the dashboard link in the sidebar for the live view."
    )

    if st.button("🔄 Refresh"):
        st.rerun()

    items = query_audit_log(limit=200)
    if not items:
        st.info("No queries yet. Ask a question in the first tab to populate.")
    else:
        # DynamoDB returns Decimal — pandas needs primitives.
        clean: list[dict] = []
        for item in items:
            row = {
                k: (float(v) if isinstance(v, Decimal) else v)
                for k, v in item.items()
            }
            clean.append(row)
        df = pd.DataFrame(clean)

        m1, m2, m3, m4 = st.columns(4)
        with m1:
            st.metric("Total Queries", len(df))
        with m2:
            pii_count = df[df.get("pii_detected", "") != "No PII detected"].shape[0] \
                if "pii_detected" in df.columns else 0
            st.metric("PII Detected", pii_count)
        with m3:
            high_conf = df[df.get("confidence", "") == "HIGH"].shape[0] \
                if "confidence" in df.columns else 0
            st.metric("High Confidence", high_conf)
        with m4:
            escalated = df[df.get("escalated", "") == "True"].shape[0] \
                if "escalated" in df.columns else 0
            st.metric("Escalated", escalated)

        if "cost_usd" in df.columns:
            df["_cost"] = pd.to_numeric(df["cost_usd"], errors="coerce").fillna(0)
            total_cost = df["_cost"].sum()
            avg_cost = df["_cost"].mean() if len(df) > 0 else 0.0
            st.divider()
            c1, c2 = st.columns(2)
            with c1:
                st.metric("Total Cost", f"${total_cost:.4f}")
            with c2:
                st.metric("Avg Cost / Query", f"${avg_cost:.5f}")

        st.divider()
        base_cols = ["timestamp", "user", "scrubbed_question",
                     "pii_detected", "source_document", "confidence", "escalated"]
        optional = ["request_id", "retrieval_score", "latency_ms", "cost_usd",
                    "grounding_score", "guardrail_input_action",
                    "guardrail_output_action", "response_preview"]
        cols = [c for c in base_cols + optional if c in df.columns]
        st.dataframe(df[cols], use_container_width=True, hide_index=True)

        with st.expander("⚠️ View original questions (admin only)"):
            admin_cols = [c for c in ["timestamp", "user", "original_question",
                                      "pii_detected", "request_id"]
                          if c in df.columns]
            st.dataframe(df[admin_cols], use_container_width=True, hide_index=True)

# ── Tab 3: About ──────────────────────────────────────────────────────────────
with tab3:
    st.header("About This Demo")
    st.markdown(f"""
This is the **AWS-native variant of Policy Pal**. The same pipeline as the
[local `policy-pal`](https://github.com/lightshadow1/policy-pal) demo, but
every "production AWS" column is wired up.

### The Five Enterprise Patterns

| Pattern | This (AWS) Demo | Production AWS — actual ARNs/IDs |
|---|---|---|
| **PII Scrubbing** | Amazon Comprehend `detect_pii_entities` | `comprehend.{AWS_REGION}.amazonaws.com` |
| **Grounded Responses** | Bedrock Knowledge Base + S3 Vectors | KB `{KB_ID or '(unset)'}` |
| **Input/Output Guardrails** | Bedrock Guardrails `apply_guardrail` | Guardrail `{GUARDRAIL_ID or '(unset)'}` v{GUARDRAIL_VERSION} |
| **Confidence Scoring** | LLM self-assessment + local grounding | computed in `guardrails.py` |
| **Audit Logging** | DynamoDB + CloudWatch | Table `{TABLE_NAME}` |

### Three things AWS still does **not** close

1. **Retrieval transparency** — `bedrock-agent-runtime.retrieve` returns a
   single semantic similarity score per chunk, but the chunking decisions
   themselves are hidden. We compute our own grounding score locally.
2. **Hybrid search** — Bedrock KB on S3 Vectors is semantic-only. Lexical
   matching for product names, IDs, and acronyms still has to be added on
   top via filters or a parallel keyword index.
3. **Per-team cost governance** — DynamoDB atomic counters are required
   to attribute spend by team without lag; the AWS Budgets API is too
   coarse-grained for real chargeback.

[Open the CloudWatch dashboard for live metrics →]({DASHBOARD_URL})
""")
