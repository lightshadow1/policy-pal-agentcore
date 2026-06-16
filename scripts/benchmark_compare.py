"""Compare two benchmark JSONL runs and print a Markdown report.

Computes the four metrics Post 5 needs:
1. Latency table — p50/p90/p99 per run.
2. Cost table — total + per-query, plus the input-token delta (precedent
   injection inflates input).
3. Confidence distribution shift — HIGH/LOW/NONE counts and percentages.
4. Precedent lift — per-question, did baseline → candidate flip the
   confidence? Counts of LOW→HIGH, NONE→HIGH, HIGH→LOW (regressions).

Usage
-----
::

    uv run python scripts/benchmark_compare.py \\
        --baseline /tmp/bench-baseline.jsonl \\
        --candidate /tmp/bench-warm.jsonl
"""

from __future__ import annotations

import argparse
import json
import statistics
from collections import Counter
from pathlib import Path


def _load(path: Path) -> list[dict]:
    rows = []
    with path.open() as f:
        for line in f:
            line = line.strip()
            if line:
                rows.append(json.loads(line))
    return rows


def _percentile(values: list[float], p: float) -> float:
    if not values:
        return 0.0
    s = sorted(values)
    k = max(0, min(len(s) - 1, int(round((p / 100.0) * (len(s) - 1)))))
    return s[k]


def _latency_summary(rows: list[dict], field: str = "wall_latency_ms") -> dict:
    vals = [r.get(field, 0.0) for r in rows]
    return {
        "p50": _percentile(vals, 50),
        "p90": _percentile(vals, 90),
        "p99": _percentile(vals, 99),
        "mean": statistics.mean(vals) if vals else 0.0,
    }


def _cost_summary(rows: list[dict]) -> dict:
    in_tok = sum(r.get("input_tokens", 0) for r in rows)
    out_tok = sum(r.get("output_tokens", 0) for r in rows)
    cost = sum(r.get("cost_usd", 0.0) for r in rows)
    n = max(1, len(rows))
    return {
        "input_tokens": in_tok,
        "output_tokens": out_tok,
        "total_cost_usd": cost,
        "cost_per_query_usd": cost / n,
        "input_tokens_per_query": in_tok / n,
    }


def _conf_dist(rows: list[dict]) -> Counter:
    return Counter(r.get("confidence", "NONE") for r in rows)


def _precedent_lift(baseline: list[dict], candidate: list[dict]) -> dict:
    """Per-question delta. Matches by ``question`` text (order-independent)."""
    by_q_a = {r["question"]: r for r in baseline}
    by_q_b = {r["question"]: r for r in candidate}
    shared = set(by_q_a) & set(by_q_b)
    transitions: Counter = Counter()
    details: list[dict] = []
    for q in sorted(shared):
        a = by_q_a[q].get("confidence", "NONE")
        b = by_q_b[q].get("confidence", "NONE")
        if a != b:
            transitions[f"{a}->{b}"] += 1
            details.append({"question": q, "from": a, "to": b,
                            "precedents_count": by_q_b[q].get("precedents_count", 0)})
    return {"transitions": dict(transitions), "details": details,
            "shared_count": len(shared)}


def _ms(x: float) -> str:
    return f"{x:.0f}"


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--baseline", required=True, type=Path)
    parser.add_argument("--candidate", required=True, type=Path)
    args = parser.parse_args()

    base = _load(args.baseline)
    cand = _load(args.candidate)

    base_lat = _latency_summary(base)
    cand_lat = _latency_summary(cand)
    base_cost = _cost_summary(base)
    cand_cost = _cost_summary(cand)
    base_conf = _conf_dist(base)
    cand_conf = _conf_dist(cand)
    lift = _precedent_lift(base, cand)

    print(f"# Benchmark comparison")
    print(f"- Baseline: `{args.baseline}` ({len(base)} rows, "
          f"mode={base[0].get('mode', '?') if base else '?'}, "
          f"run_id={base[0].get('run_id', '?') if base else '?'})")
    print(f"- Candidate: `{args.candidate}` ({len(cand)} rows, "
          f"mode={cand[0].get('mode', '?') if cand else '?'}, "
          f"run_id={cand[0].get('run_id', '?') if cand else '?'})")
    print()

    print("## Latency (wall-clock, ms)")
    print()
    print("| Metric | Baseline | Candidate | Delta |")
    print("|---|---:|---:|---:|")
    for m in ("p50", "p90", "p99", "mean"):
        d = cand_lat[m] - base_lat[m]
        sign = "+" if d >= 0 else ""
        print(f"| {m} | {_ms(base_lat[m])} | {_ms(cand_lat[m])} "
              f"| {sign}{_ms(d)} |")
    print()

    print("## Cost (USD)")
    print()
    print("| Metric | Baseline | Candidate | Delta |")
    print("|---|---:|---:|---:|")
    for label, key, fmt in (
        ("Total cost", "total_cost_usd", "{:.4f}"),
        ("Cost / query", "cost_per_query_usd", "{:.6f}"),
        ("Input tok / query", "input_tokens_per_query", "{:.0f}"),
    ):
        a = base_cost[key]
        b = cand_cost[key]
        delta = b - a
        sign = "+" if delta >= 0 else ""
        print(f"| {label} | {fmt.format(a)} | {fmt.format(b)} "
              f"| {sign}{fmt.format(delta)} |")
    print()

    print("## Confidence distribution")
    print()
    print("| Bucket | Baseline | Candidate |")
    print("|---|---:|---:|")
    for c in ("HIGH", "LOW", "NONE"):
        print(f"| {c} | {base_conf.get(c, 0)} | {cand_conf.get(c, 0)} |")
    print()

    if lift["transitions"]:
        print(f"## Precedent lift (per-question over {lift['shared_count']} shared queries)")
        print()
        print("| Transition | Count |")
        print("|---|---:|")
        for k, v in sorted(lift["transitions"].items()):
            print(f"| {k} | {v} |")
        print()
        print("### Detail (questions whose confidence shifted)")
        print()
        print("| Question | From | To | Precedents |")
        print("|---|---|---|---:|")
        for d in lift["details"]:
            q = d["question"][:80] + ("…" if len(d["question"]) > 80 else "")
            print(f"| {q} | {d['from']} | {d['to']} | {d['precedents_count']} |")
        print()
    else:
        print("## Precedent lift")
        print()
        print("No confidence transitions between the two runs "
              "(question-level outcomes identical).")
        print()

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
