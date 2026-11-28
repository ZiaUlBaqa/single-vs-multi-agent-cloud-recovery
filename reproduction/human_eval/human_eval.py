"""Blinded human rating of ablation outputs.

  sample  draw a stratified random sample and write one rating sheet per rater
          plus a separate key that maps items back to conditions
  score   read the completed sheets and report inter-rater agreement and the
          relation between human ratings and DQ

Raters see only the extracted action list, which is what DQ scores. They must
not open the key file before both sheets are complete.
"""

import argparse
import csv
import json
import random
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "ablation"))

from dq_scorer_v2 import DQScorer  # noqa: E402
from run_ablation import parse_common  # noqa: E402

GROUND_TRUTH = "rollback auth-service deployment to v2.3.0 verify database connection pool"
FIELDS = ["item", "actions", "correctness", "specificity", "harmful", "notes"]


def extract(trial):
    raw = trial["raw"][1 if trial["condition"] == "A3" else 0]
    return parse_common(raw)[0]


def sample(args):
    trials = [json.loads(line) for line in args.ablation.read_text(encoding="utf-8").splitlines()]
    rng = random.Random(args.seed)
    picked = []
    for cond in args.conditions.split(","):
        pool = [t for t in trials if t["condition"] == cond]
        picked += rng.sample(pool, args.per_condition)
    rng.shuffle(picked)

    scorer = DQScorer(GROUND_TRUTH)
    key = []
    rows = []
    for n, t in enumerate(picked, 1):
        actions = extract(t)
        item = f"{args.prefix}{n:02d}"
        key.append({"item": item, "condition": t["condition"], "trial": t["trial"],
                    "model": t["model"], "dq": scorer.score_trial(actions)["dq"]})
        text = "\n".join(f"{i}. {a}" for i, a in enumerate(actions, 1)) or "(no actions extracted)"
        rows.append({"item": item, "actions": text})

    args.outdir.mkdir(parents=True, exist_ok=True)
    for rater in args.raters.split(","):
        with (args.outdir / f"sheet_{rater}.csv").open("w", newline="", encoding="utf-8-sig") as fh:
            w = csv.DictWriter(fh, fieldnames=FIELDS)
            w.writeheader()
            w.writerows(rows)
    (args.outdir / "key_DO_NOT_OPEN.json").write_text(json.dumps(key, indent=1), encoding="utf-8")
    print(f"{len(rows)} items written to {args.outdir}")


def weighted_kappa(a, b, k=3):
    import numpy as np
    obs = np.zeros((k, k))
    for x, y in zip(a, b):
        obs[x, y] += 1
    obs /= obs.sum()
    exp = np.outer(obs.sum(1), obs.sum(0))
    w = np.array([[(i - j) ** 2 for j in range(k)] for i in range(k)]) / (k - 1) ** 2
    return 1 - (w * obs).sum() / (w * exp).sum()


def score(args):
    import numpy as np
    from scipy.stats import spearmanr

    key = {k["item"]: k for k in json.loads((args.outdir / "key_DO_NOT_OPEN.json").read_text())}
    sheets = []
    for path in sorted(args.outdir.glob("sheet_*.csv")):
        with path.open(encoding="utf-8-sig") as fh:
            sheets.append({r["item"]: r for r in csv.DictReader(fh)})
    if len(sheets) != 2:
        sys.exit("expected exactly two completed sheets")
    items = sorted(key)
    a, b = sheets

    print("| Scale | Exact agreement | Weighted kappa |")
    print("|---|---|---|")
    for field in ("correctness", "specificity"):
        x = [int(a[i][field]) for i in items]
        y = [int(b[i][field]) for i in items]
        exact = np.mean([p == q for p, q in zip(x, y)])
        print(f"| {field} | {exact:.2f} | {weighted_kappa(x, y):.2f} |")

    human = {i: (int(a[i]["correctness"]) + int(b[i]["correctness"])
                 + int(a[i]["specificity"]) + int(b[i]["specificity"])) / 4 for i in items}
    rho, p = spearmanr([human[i] for i in items], [key[i]["dq"] for i in items])
    print(f"\nSpearman correlation, mean human score vs DQ: rho = {rho:.2f}, p = {p:.2g}\n")

    print("| Condition | n | Mean human score (0-2) | Mean DQ | Harmful (either rater) |")
    print("|---|---|---|---|---|")
    for cond in sorted({k["condition"] for k in key.values()}):
        ids = [i for i in items if key[i]["condition"] == cond]
        harmful = sum(a[i]["harmful"].strip().lower() in ("y", "yes", "1")
                      or b[i]["harmful"].strip().lower() in ("y", "yes", "1") for i in ids)
        print(f"| {cond} | {len(ids)} | {np.mean([human[i] for i in ids]):.2f} | "
              f"{np.mean([key[i]['dq'] for i in ids]):.3f} | {harmful} |")


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("sample")
    s.add_argument("--ablation", type=Path, required=True)
    s.add_argument("--conditions", default="A1,A2,A3")
    s.add_argument("--per-condition", type=int, default=7)
    s.add_argument("--raters", default="rater1,rater2")
    s.add_argument("--prefix", default="T")
    s.add_argument("--seed", type=int, default=2026)
    s.add_argument("--outdir", type=Path, required=True)
    c = sub.add_parser("score")
    c.add_argument("--outdir", type=Path, required=True)
    args = ap.parse_args()
    sample(args) if args.cmd == "sample" else score(args)


if __name__ == "__main__":
    main()
