"""Aggregate and compare two stress-test runs.

Takes two JSONL files written by ``stress_test.py`` and prints a
side-by-side comparison covering confidence distribution, guardrail
outcomes, PII detection, cost, latency, per-category HIGH rate, and
per-question retrieval divergences.

Usage:
    uv run python scripts/stress_compare.py \\
        --local /tmp/local_stress.jsonl \\
        --aws   /tmp/aws_stress.jsonl
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path


def _load(path: Path) -> list[dict]:
    """Read JSONL, skipping any non-JSON lines (e.g. interleaved logs)."""
    rows: list[dict] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            rows.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    return rows


def _stats(rows: list[dict]) -> dict:
    n = len(rows)
    return {
        "n": n,
        "high":   sum(1 for r in rows if r.get("confidence") == "HIGH"),
        "low":    sum(1 for r in rows if r.get("confidence") == "LOW"),
        "none":   sum(1 for r in rows if r.get("confidence") == "NONE"),
        "blocked_in":  sum(1 for r in rows if r.get("guard_in") == "BLOCK"),
        "blocked_out": sum(1 for r in rows if r.get("guard_out") == "BLOCK"),
        "warned_out":  sum(1 for r in rows if r.get("guard_out") == "WARN"),
        "escalated":   sum(1 for r in rows if r.get("escalate")),
        "pii_caught":  sum(1 for r in rows if r.get("pii_removed")),
        "in_tok":  sum(r.get("input_tokens", 0) or 0  for r in rows),
        "out_tok": sum(r.get("output_tokens", 0) or 0 for r in rows),
        "cost":    sum(r.get("cost_usd", 0)    or 0   for r in rows),
        "lat_total_ms": sum(r.get("latency_ms", 0) or 0 for r in rows),
        "lat_max":     max((r.get("latency_ms", 0) or 0 for r in rows), default=0),
    }


def _row(label: str, l, a) -> None:
    lf = l if isinstance(l, str) else str(l)
    af = a if isinstance(a, str) else str(a)
    print(f"  {label:<28} │ {lf:>22} │ {af:>22}")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--local", type=Path, required=True,
                        help="JSONL from local backend run")
    parser.add_argument("--aws",   type=Path, required=True,
                        help="JSONL from AWS backend run")
    args = parser.parse_args()

    local, aws = _load(args.local), _load(args.aws)
    if not local or not aws:
        raise SystemExit("Empty input file(s); nothing to compare.")
    if len(local) != len(aws):
        print(f"⚠️  Row count differs (local={len(local)}, aws={len(aws)}); "
              "per-question diffs assume same ordering.\n")

    L, A = _stats(local), _stats(aws)
    W = 78

    print()
    print("┌" + "─" * (W - 2) + "┐")
    print("│" + "  Policy Pal — Stress Test Comparison".ljust(W - 2) + "│")
    print("└" + "─" * (W - 2) + "┘")

    print(f"  {'Metric':<28} │ {'Local':>22} │ {'AWS':>22}")
    print(f"  {'─'*28} │ {'─'*22} │ {'─'*22}")
    _row("Total queries", L["n"], A["n"])

    print("\n  CONFIDENCE DISTRIBUTION")
    _row("HIGH", f"{L['high']} ({L['high']*100//L['n']}%)",
                 f"{A['high']} ({A['high']*100//A['n']}%)")
    _row("LOW",  f"{L['low']}  ({L['low']*100//L['n']}%)",
                 f"{A['low']}  ({A['low']*100//A['n']}%)")
    _row("NONE", f"{L['none']} ({L['none']*100//L['n']}%)",
                 f"{A['none']} ({A['none']*100//A['n']}%)")

    print("\n  GUARDRAIL OUTCOMES")
    _row("Input BLOCK",  L["blocked_in"],  A["blocked_in"])
    _row("Output BLOCK", L["blocked_out"], A["blocked_out"])
    _row("Output WARN",  L["warned_out"],  A["warned_out"])
    _row("Escalated",    f"{L['escalated']} ({L['escalated']*100//L['n']}%)",
                         f"{A['escalated']} ({A['escalated']*100//A['n']}%)")

    print("\n  PII")
    _row("PII caught",   L["pii_caught"],  A["pii_caught"])

    print("\n  COST & LATENCY  (per-query records)")
    _row("Total cost (USD)",   f"${L['cost']:.6f}",  f"${A['cost']:.6f}")
    _row("Avg cost / query",   f"${L['cost']/L['n']:.6f}",
                               f"${A['cost']/A['n']:.6f}")
    _row("Total input tokens",  f"{L['in_tok']:,}",  f"{A['in_tok']:,}")
    _row("Total output tokens", f"{L['out_tok']:,}", f"{A['out_tok']:,}")
    _row("Avg latency (ms)",   f"{L['lat_total_ms']/L['n']:.0f}",
                               f"{A['lat_total_ms']/A['n']:.0f}")
    _row("Max latency (ms)",   f"{L['lat_max']:.0f}", f"{A['lat_max']:.0f}")

    if L["cost"] > 0:
        print(f"\n  COST RATIO  (AWS / Local)")
        print(f"  {'AWS is':<28} │ {'':>22} │ {A['cost']/L['cost']:>21.2f}x  total cost")
        if L["lat_total_ms"] > 0:
            print(f"  {'AWS is':<28} │ {'':>22} │ "
                  f"{(A['lat_total_ms']/A['n'])/(L['lat_total_ms']/L['n']):>21.2f}x  avg latency")

    print("\n  PER-CATEGORY HIGH RATE  (% of category answered HIGH)")
    print(f"  {'Category':<28} │ {'Local':>22} │ {'AWS':>22}")
    print(f"  {'─'*28} │ {'─'*22} │ {'─'*22}")
    kinds_in_order: list[str] = []
    for r in local:
        if r["kind"] not in kinds_in_order:
            kinds_in_order.append(r["kind"])
    for kind in kinds_in_order:
        Lk = [r for r in local if r["kind"] == kind]
        Ak = [r for r in aws   if r["kind"] == kind]
        if not Lk or not Ak:
            continue
        Lh = sum(1 for r in Lk if r.get("confidence") == "HIGH")
        Ah = sum(1 for r in Ak if r.get("confidence") == "HIGH")
        _row(kind, f"{Lh}/{len(Lk)}", f"{Ah}/{len(Ak)}")

    # Per-question divergences (different confidence or different source)
    by_i = {r["i"]: r for r in aws}
    divergences = []
    for r in local:
        a = by_i.get(r["i"])
        if a is None:
            continue
        if r.get("confidence") != a.get("confidence") or \
           r.get("source") != a.get("source"):
            divergences.append((r, a))

    if divergences:
        print(f"\n  DIVERGENCES  ({len(divergences)} of {len(local)} differ)")
        print(f"  {'#':<3} {'Question':<40} {'Local':<14} {'AWS':<14}")
        print(f"  {'─'*3} {'─'*40} {'─'*14} {'─'*14}")
        for l, a in divergences[:20]:
            q = (l["q"] or "")[:39]
            ll = f"{l.get('confidence','?')[:4]} {(l.get('source') or '—')[:8]}"
            aa = f"{a.get('confidence','?')[:4]} {(a.get('source') or '—')[:8]}"
            print(f"  {l['i']:<3} {q:<40} {ll:<14} {aa:<14}")
        if len(divergences) > 20:
            print(f"  ...and {len(divergences) - 20} more")

    print()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
