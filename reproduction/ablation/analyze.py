"""Summarise ablation and upstream runs.

Usage:
  python analyze.py --ablation results/tinyllama.jsonl \
      --upstream results/upstream_all_trials.json --out results/summary.md

Every trial is rescored with the upstream DQ scorer. Means come with 95%
percentile bootstrap intervals; pairwise comparisons use a two-sided
Mann-Whitney U test with Cliff's delta as the effect size and a Holm
correction within each metric.
"""

import argparse
import json
from pathlib import Path

import numpy as np
from scipy.stats import mannwhitneyu

from dq_scorer_v2 import DQScorer

GROUND_TRUTH = "rollback auth-service deployment to v2.3.0 verify database connection pool"
COMPARISONS = [("C2", "C3", "upstream single vs multi"),
               ("A0", "A1", "parser defaults removed"),
               ("A1", "A2", "prompt with diagnosis and risk"),
               ("A2", "A3", "decomposition")]
N_BOOT = 10_000


def load(ablation_paths, upstream_path, reparse=False):
    trials = []
    for path in ablation_paths:
        for line in Path(path).read_text(encoding="utf-8").splitlines():
            trials.append(json.loads(line))
    if upstream_path:
        for t in json.loads(Path(upstream_path).read_text(encoding="utf-8"))["trials"]:
            t["n_calls"] = {"C1": 0, "C2": 1, "C3": 2}[t["condition"]]
            t["parse_status"] = "fallback" if t.get("fallback") else "n/a"
            trials.append(t)
    if reparse:
        from run_ablation import parse_common
        for t in trials:
            if t["condition"] in ("A1", "A2", "A3"):
                t["actions"], t["parse_status"] = parse_common(t["raw"][1 if t["condition"] == "A3" else 0])
    scorer = DQScorer(GROUND_TRUTH)
    for t in trials:
        t.update(scorer.score_trial(t["actions"]))
    return trials


def boot_ci(x, rng, stat=np.mean):
    x = np.asarray(x, dtype=float)
    idx = rng.integers(0, len(x), size=(N_BOOT, len(x)))
    return np.percentile(stat(x[idx], axis=1), [2.5, 97.5])


def boot_diff_ci(x, y, rng):
    x, y = np.asarray(x, float), np.asarray(y, float)
    bx = x[rng.integers(0, len(x), size=(N_BOOT, len(x)))].mean(axis=1)
    by = y[rng.integers(0, len(y), size=(N_BOOT, len(y)))].mean(axis=1)
    return np.percentile(by - bx, [2.5, 97.5])


def cliffs_delta(x, y):
    x, y = np.asarray(x)[:, None], np.asarray(y)[None, :]
    return float(((y > x).sum() - (y < x).sum()) / (x.size * y.size))


def holm(pvals):
    order = np.argsort(pvals)
    adjusted = np.empty(len(pvals))
    running = 0.0
    for rank, i in enumerate(order):
        running = max(running, (len(pvals) - rank) * pvals[i])
        adjusted[i] = min(running, 1.0)
    return adjusted


def fmt_ci(ci, digits):
    return f"[{ci[0]:.{digits}f}, {ci[1]:.{digits}f}]"


def summarise(trials, rng):
    groups = {}
    for t in trials:
        groups.setdefault(t["condition"], []).append(t)

    lines = ["| Condition | n | Parsed | Mean DQ [95% CI] | SD DQ | DQ > 0.5 | "
             "Mean T2U s [95% CI] | Median T2U s | Calls | Unique action sets |",
             "|---|---|---|---|---|---|---|---|---|---|"]
    for cond in sorted(groups):
        g = groups[cond]
        dq = [t["dq"] for t in g]
        t2u = [t["t2u"] for t in g]
        parsed = sum(t["parse_status"].startswith("parsed") for t in g)
        parsed_col = f"{parsed}/{len(g)}" if cond.startswith("A") else "n/a"
        unique = len({tuple(t["actions"]) for t in g})
        lines.append(
            f"| {cond} | {len(g)} | {parsed_col} | {np.mean(dq):.3f} {fmt_ci(boot_ci(dq, rng), 3)} | "
            f"{np.std(dq, ddof=1):.3f} | {sum(d > 0.5 for d in dq)}/{len(g)} | "
            f"{np.mean(t2u):.1f} {fmt_ci(boot_ci(t2u, rng), 1)} | {np.median(t2u):.1f} | "
            f"{g[0]['n_calls']} | {unique} |")

    fallbacks = sum(t["parse_status"] == "fallback" for t in trials)
    lines += ["", f"Upstream trials that used the evaluator fallback: {fallbacks}", ""]

    for metric, label, digits in (("dq", "DQ", 3), ("t2u", "T2U (s)", 1)):
        rows = []
        for a, b, what in COMPARISONS:
            if a not in groups or b not in groups:
                continue
            x = [t[metric] for t in groups[a]]
            y = [t[metric] for t in groups[b]]
            if np.ptp(x + y) == 0:
                p = 1.0
            else:
                p = mannwhitneyu(x, y, alternative="two-sided").pvalue
            rows.append([f"{a} vs {b}", what, np.mean(y) - np.mean(x),
                         boot_diff_ci(x, y, rng), cliffs_delta(x, y), p])
        if not rows:
            continue
        adj = holm(np.array([r[5] for r in rows]))
        lines += [f"**{label}**", "",
                  "| Comparison | Isolates | Mean difference [95% CI] | Cliff's delta | p (Holm) |",
                  "|---|---|---|---|---|"]
        for r, p in zip(rows, adj):
            lines.append(f"| {r[0]} | {r[1]} | {r[2]:+.{digits}f} {fmt_ci(r[3], digits)} | "
                         f"{r[4]:+.2f} | {p:.2g} |")
        lines.append("")
    return "\n".join(lines)


def main():
    ap = argparse.ArgumentParser(description="Summarise ablation results.")
    ap.add_argument("--ablation", nargs="*", default=[])
    ap.add_argument("--upstream")
    ap.add_argument("--out", type=Path)
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--reparse", action="store_true",
                    help="re-extract A1-A3 actions from the stored raw output with the current parser")
    args = ap.parse_args()

    report = summarise(load(args.ablation, args.upstream, args.reparse),
                       np.random.default_rng(args.seed))
    print(report)
    if args.out:
        args.out.write_text(report + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
