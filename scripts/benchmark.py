"""Run the 50-question set against one backend and capture perf metrics.

Mirrors stress_test.py's shape (same QUESTIONS, same JSONL output) but
captures the four metrics Post 5 cares about: latency, cost, confidence
distribution, precedent count.

Modes
-----
* ``local-baseline`` — direct ``policy_engine.ask_policy`` call. Use
  inside ``policy-pal-aws`` (which has no memory wiring) for the "before"
  baseline.
* ``local-memory`` — direct ``policy_engine.ask_policy`` call. Use
  inside ``policy-pal-agentcore`` with ``AGENTCORE_MEMORY_ID`` set.
* ``deployed`` — go through ``policy_client.ask``. Requires
  ``AGENTCORE_AGENT_ARN`` set in the environment.

For the precedent-lift chart, run twice in ``local-memory`` or
``deployed`` mode:

    # Cold (memory empty)
    uv run python scripts/benchmark.py --mode local-memory \\
        --run-id cold --output /tmp/bench-cold.jsonl

    # Wait ~2 minutes for AgentCore episodic extraction to finish

    # Warm (memory populated)
    uv run python scripts/benchmark.py --mode local-memory \\
        --run-id warm --output /tmp/bench-warm.jsonl

    uv run python scripts/benchmark_compare.py \\
        --baseline /tmp/bench-cold.jsonl --candidate /tmp/bench-warm.jsonl
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

# Reuse the exact question set from stress_test.py so per-question matching
# across stress and benchmark runs is trivial.
try:
    from scripts.stress_test import QUESTIONS  # type: ignore
except ImportError:
    from stress_test import QUESTIONS  # type: ignore


def _now_iso() -> str:
    return dt.datetime.utcnow().replace(microsecond=0).isoformat() + "Z"


def _invoke_local(question: str, user: str = "bench") -> dict:
    """Direct in-process call. Works in both policy-pal-aws and the new repo."""
    from policy_engine import ask_policy  # local import → respects CWD
    import dataclasses
    return dataclasses.asdict(ask_policy(question, user=user))


def _invoke_deployed(question: str, user: str = "bench") -> dict:
    """HTTP through the deployed runtime. Requires policy_client.py present."""
    from policy_client import ask
    return ask(question, user=user)


def _precedents_count(mode: str, question: str) -> int:
    """Best-effort: ask memory_client how many precedents would be returned.

    On ``local-baseline`` (no memory_client) this is always 0. On the
    other modes we call ``retrieve_precedents`` and count — same call
    the pipeline made internally, so latency double-counts a bit; that
    is fine because we report this metric separately.
    """
    if mode == "local-baseline":
        return 0
    try:
        from memory_client import retrieve_precedents
        return len(retrieve_precedents(question, k=3))
    except Exception:
        return 0


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--mode",
                        choices=("local-baseline", "local-memory", "deployed"),
                        required=True)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--run-id",
                        default=dt.datetime.utcnow().strftime("%Y%m%dT%H%M%S"))
    parser.add_argument("--user", default="bench")
    args = parser.parse_args()

    if args.mode == "deployed" and not os.getenv("AGENTCORE_AGENT_ARN"):
        print("AGENTCORE_AGENT_ARN must be set for --mode deployed",
              file=sys.stderr)
        return 1

    invoke = _invoke_deployed if args.mode == "deployed" else _invoke_local

    args.output.parent.mkdir(parents=True, exist_ok=True)
    confidences = {"HIGH": 0, "LOW": 0, "NONE": 0}
    n = 0
    with args.output.open("w") as f:
        for category, question in QUESTIONS:
            n += 1
            prec_n = _precedents_count(args.mode, question)
            t0 = time.perf_counter()
            try:
                resp = invoke(question, user=args.user)
            except Exception as exc:  # noqa: BLE001
                resp = {
                    "answer": f"<bench-error: {exc}>",
                    "confidence": "NONE",
                    "escalate": True,
                    "latency_ms": 0.0,
                    "input_tokens": 0, "output_tokens": 0,
                    "cost_usd": 0.0,
                    "source": "none", "request_id": "",
                }
            wall_ms = (time.perf_counter() - t0) * 1000.0
            confidences[resp.get("confidence", "NONE")] = confidences.get(
                resp.get("confidence", "NONE"), 0) + 1
            row = {
                "run_id": args.run_id,
                "mode": args.mode,
                "ts": _now_iso(),
                "category": category,
                "question": question,
                # latency from the response (pipeline-internal) plus
                # wall-clock (caller view; includes HTTP overhead in
                # deployed mode).
                "latency_ms": resp.get("latency_ms", 0.0),
                "wall_latency_ms": round(wall_ms, 1),
                "input_tokens": resp.get("input_tokens", 0),
                "output_tokens": resp.get("output_tokens", 0),
                "cost_usd": resp.get("cost_usd", 0.0),
                "confidence": resp.get("confidence", "NONE"),
                "escalate": bool(resp.get("escalate", False)),
                "precedents_count": prec_n,
                "request_id": resp.get("request_id", ""),
            }
            f.write(json.dumps(row) + "\n")
            f.flush()
            print(f"  {n:2}/{len(QUESTIONS):2}  "
                  f"{row['confidence']:5}  "
                  f"{int(row['wall_latency_ms']):5}ms  "
                  f"prec={prec_n}  ·  {question[:60]}")

    print()
    print(f"Wrote {n} rows to {args.output}")
    print(f"Confidence: HIGH={confidences['HIGH']}  "
          f"LOW={confidences['LOW']}  NONE={confidences['NONE']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
