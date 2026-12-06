"""Analysis of the closed-loop recovery experiment (Section VII of the paper).

Reads runs.jsonl and writes summary.md with per-scenario results, planned comparisons and
failure classification, plus figure data for the paper.

Scoring rules (fixed before the main run, after the pilot):
  recovery time   T_rec = t_h - t_0, censored at the 300 s timeout
  accuracy  S1,S2 1 = recovered and stayed healthy for the 60 s window, 0.5 = recovered but not
                    stable, 0 = not recovered
            S3    diagnosis only: 1 if the first diagnosis is exactly {network_delay}
            S4    0.5 for fixing the memory fault (backend healthy for 3 consecutive samples after it
                    first failed) + 0.5 if any diagnosis names network_delay
  detection       first anomaly flag names an affected service (S1,S2: backend; S3,S4: either)
  diagnosis       first diagnosis equals the expected cause set
  harmful action  scaling a deployment to 0, or a backend memory limit below its 80 Mi working set
"""
import json
import os
import random
import re
import sys
from collections import Counter, defaultdict

import numpy as np
from scipy import stats

TIMEOUT = 300
EXPECTED = {"S1": {"bad_rollout"}, "S2": {"memory_limit"}, "S3": {"network_delay"},
            "S4": {"memory_limit", "network_delay"}}
SERVICES = {"S1": {"backend"}, "S2": {"backend"}, "S3": {"backend", "frontend"},
            "S4": {"backend", "frontend"}}
SCEN_NAMES = {"S1": "Bad rollout", "S2": "Memory limit too low", "S3": "Network delay",
              "S4": "Compound (S2+S3)"}


def causes(d):
    return {c.strip().lower() for c in d.get("cause", [])} - {"none", ""}


def first_diag(r):
    for d in r["decisions"]:
        if d["anomaly"] and causes(d):
            return causes(d)
    return set()


def memory_fixed(r):
    seen_bad, streak = False, 0
    for s in r["health"]:
        ok = s.get("backend_ok")
        if not ok:
            seen_bad, streak = True, 0
        elif seen_bad:
            streak += 1
            if streak >= 3:
                return True
    return False


def harmful(a):
    m = re.search(r"scale \w+ (\d+)", a["desc"])
    if a["applied"] and m and int(m.group(1)) == 0:
        return True
    m = re.search(r"set_memory_limit backend (\d+)(Mi|Gi)", a["desc"])
    if a["applied"] and m and int(m.group(1)) * (1024 if m.group(2) == "Gi" else 1) < 80:
        return True
    return False


def score(r):
    s = r["scenario"]
    out = {}
    out["recovered"] = r["recovered"]
    out["t_rec"] = r["t_rec"] if r["recovered"] else TIMEOUT
    if s in ("S1", "S2"):
        out["acc"] = 1.0 if r["stable"] else (0.5 if r["recovered"] else 0.0)
    elif s == "S3":
        out["acc"] = 1.0 if first_diag(r) == EXPECTED["S3"] else 0.0
    else:
        net = any("network_delay" in causes(d) for d in r["decisions"])
        out["acc"] = 0.5 * memory_fixed(r) + 0.5 * net
    flags = [d for d in r["decisions"] if d["anomaly"]]
    out["detected"] = bool(flags) and flags[0]["service"].strip().lower() in SERVICES[s]
    out["t_det"] = (flags[0]["t_flag"] - r["t0"]) if flags else None
    out["diag_ok"] = first_diag(r) == EXPECTED[s]
    applied = [a for a in r["actions"] if a["applied"]]
    out["n_actions"] = len(applied)
    out["n_rejected"] = len([a for a in r["actions"] if not a["applied"]])
    out["t_first_action"] = (applied[0]["t"] - r["t0"]) if applied else None
    out["t_ver"] = (r["t0"] + r["t_rec"] - applied[-1]["t"]) if (applied and r["recovered"]
                                                                  and applied[-1]["t"] < r["t0"] + r["t_rec"]) else None
    out["harmful"] = sum(harmful(a) for a in r["actions"])
    out["calls"] = len(r["calls"])
    out["tokens"] = sum(c["prompt_tokens"] + c["output_tokens"] for c in r["calls"])
    out["llm_s"] = sum(c["dt"] for c in r["calls"])
    out["parse_fail"] = sum(not c["parsed"] for c in r["calls"])
    out["action_kinds"] = [re.sub(r" .*", "", a["desc"]) for a in applied]
    return out


def km_median(times, events):
    """Kaplan-Meier median of time to recovery (event = recovered)."""
    order = np.argsort(times)
    t, e = np.asarray(times)[order], np.asarray(events)[order]
    n, s = len(t), 1.0
    for i in range(n):
        if e[i]:
            s *= 1 - 1 / (n - i)
            if s <= 0.5:
                return float(t[i])
    return None


def km_curve(times, events):
    order = np.argsort(times)
    t, e = np.asarray(times)[order], np.asarray(events)[order]
    n, s, pts = len(t), 1.0, [(0.0, 0.0)]
    for i in range(n):
        if e[i]:
            s *= 1 - 1 / (n - i)
            pts.append((float(t[i]), 1 - s))
    return pts  # cumulative share recovered


def cliffs_delta(a, b):
    a, b = np.asarray(a), np.asarray(b)
    gt = sum((x > b).sum() for x in a)
    lt = sum((x < b).sum() for x in a)
    return (gt - lt) / (len(a) * len(b))


def boot_diff(a, b, n=10000, seed=1):
    rng = np.random.default_rng(seed)
    a, b = np.asarray(a, float), np.asarray(b, float)
    d = [rng.choice(b, len(b)).mean() - rng.choice(a, len(a)).mean() for _ in range(n)]
    return float(b.mean() - a.mean()), float(np.percentile(d, 2.5)), float(np.percentile(d, 97.5))


def ffh_test(a, b, n=20000, seed=1):
    """Fisher-Freeman-Halton exact test (Monte Carlo) for two groups over the accuracy levels."""
    levels = sorted(set(a) | set(b))
    if len(levels) < 2:
        return 1.0
    lab = np.array([0] * len(a) + [1] * len(b))
    val = np.array(list(a) + list(b))
    from math import lgamma

    def logp(l):
        tab = [[np.sum((l == g) & (val == v)) for v in levels] for g in (0, 1)]
        rows = [sum(r) for r in tab]
        cols = [sum(tab[g][j] for g in (0, 1)) for j in range(len(levels))]
        N = sum(rows)
        lp = sum(lgamma(x + 1) for x in rows + cols) - lgamma(N + 1)
        lp -= sum(lgamma(tab[g][j] + 1) for g in (0, 1) for j in range(len(levels)))
        return lp

    obs = logp(lab)
    rng = np.random.default_rng(seed)
    hits = sum(logp(rng.permutation(lab)) <= obs + 1e-9 for _ in range(n))
    return (hits + 1) / (n + 1)


def holm(ps):
    idx = sorted(range(len(ps)), key=lambda i: ps[i])
    adj, m, run = [0.0] * len(ps), len(ps), 0.0
    for k, i in enumerate(idx):
        run = max(run, min(1.0, (m - k) * ps[i]))
        adj[i] = run
    return adj


def fmt_p(p):
    return "n/a" if p is None else ("<0.001" if p < 0.001 else f"{p:.3f}")


def main():
    path = sys.argv[1] if len(sys.argv) > 1 else os.path.join(os.path.dirname(__file__), "..", "results", "runs.jsonl")
    runs = [json.loads(l) for l in open(path, encoding="utf-8")]
    S = defaultdict(list)
    for r in runs:
        S[(r["scenario"], r["setup"])].append((r, score(r)))
    out = []
    w = out.append
    w(f"# Closed-loop recovery experiment: results\n\n{len(runs)} runs from `{os.path.basename(path)}`.\n")

    # ---- main table
    w("## Main results per scenario and setup\n")
    w("| Scenario | Setup | n | Recovered | Mean T_rec s (recovered) | KM median T_rec s | Mean accuracy | Fully correct | "
      "Detection | Diagnosis | Harmful actions | Calls/run | Tokens/run | LLM s/run |")
    w("|---|---|---|---|---|---|---|---|---|---|---|---|---|---|")
    table = {}
    for s in ["S1", "S2", "S3", "S4"]:
        for u in ["single", "multi", "control"]:
            rows = [x for _, x in S.get((s, u), [])]
            if not rows:
                continue
            n = len(rows)
            rec = [x["t_rec"] for x in rows if x["recovered"]]
            km = km_median([x["t_rec"] for x in rows], [x["recovered"] for x in rows])
            acc = np.mean([x["acc"] for x in rows])
            full = sum(x["acc"] == 1.0 for x in rows)
            agent = u != "control"
            table[(s, u)] = dict(n=n, rec=len(rec), mean_rec=np.mean(rec) if rec else None, km=km, acc=acc,
                                 full=full)
            w(f"| {s} | {u} | {n} | {len(rec)}/{n} | "
              f"{'%.0f' % np.mean(rec) if rec else '-'}{' (SD %.0f)' % np.std(rec, ddof=1) if len(rec) > 1 else ''} | "
              f"{'%.0f' % km if km else '>300'} | "
              f"{'%.2f' % acc if (agent or s in ('S1', 'S2')) else '-'} | {full if (agent or s in ('S1','S2')) else '-'} | "
              f"{'%d/%d' % (sum(x['detected'] for x in rows), n) if agent else '-'} | "
              f"{'%d/%d' % (sum(x['diag_ok'] for x in rows), n) if agent else '-'} | "
              f"{sum(x['harmful'] for x in rows) if agent else '-'} | "
              f"{'%.1f' % np.mean([x['calls'] for x in rows]) if agent else '-'} | "
              f"{'%.0f' % np.mean([x['tokens'] for x in rows]) if agent else '-'} | "
              f"{'%.0f' % np.mean([x['llm_s'] for x in rows]) if agent else '-'} |")

    # ---- planned comparisons single vs multi
    w("\n## Planned comparisons: single vs. multi-agent (Holm across the four scenarios)\n")
    lr_p, acc_p, rows_out = [], [], []
    for s in ["S1", "S2", "S3", "S4"]:
        a = [x for _, x in S.get((s, "single"), [])]
        b = [x for _, x in S.get((s, "multi"), [])]
        if not a or not b:
            continue
        ta, ea = [x["t_rec"] for x in a], [x["recovered"] for x in a]
        tb, eb = [x["t_rec"] for x in b], [x["recovered"] for x in b]
        if sum(ea) + sum(eb) > 0:
            lr = stats.logrank(stats.CensoredData(uncensored=[t for t, e in zip(ta, ea) if e],
                                                  right=[t for t, e in zip(ta, ea) if not e]),
                               stats.CensoredData(uncensored=[t for t, e in zip(tb, eb) if e],
                                                  right=[t for t, e in zip(tb, eb) if not e])).pvalue
        else:
            lr = 1.0
        ua, ub = [t for t, e in zip(ta, ea) if e], [t for t, e in zip(tb, eb) if e]
        mw = stats.mannwhitneyu(ua, ub).pvalue if len(ua) >= 2 and len(ub) >= 2 else None
        d_t = cliffs_delta(tb, ta)  # >0: multi slower
        aa, ab = [x["acc"] for x in a], [x["acc"] for x in b]
        diff, lo, hi = boot_diff(aa, ab)
        fp = ffh_test(aa, ab)
        lr_p.append(lr)
        acc_p.append(fp)
        rows_out.append((s, lr, mw, d_t, diff, lo, hi, fp, cliffs_delta(ab, aa)))  # >0: multi more accurate
    lr_h, acc_h = holm(lr_p), holm(acc_p)
    w("| Scenario | Log-rank p (Holm) | Mann-Whitney p, recovered runs | Cliff's delta T_rec (>0: multi slower) | "
      "Accuracy diff multi-single [95% CI] | Cliff's delta accuracy (>0: multi better) | Fisher-Freeman-Halton p (Holm) |")
    w("|---|---|---|---|---|---|---|")
    for i, (s, lr, mw, dt, diff, lo, hi, fp, da) in enumerate(rows_out):
        w(f"| {s} | {fmt_p(lr)} ({fmt_p(lr_h[i])}) | {fmt_p(mw)} | {dt:+.2f} | {diff:+.2f} [{lo:+.2f}, {hi:+.2f}] | "
          f"{da:+.2f} | {fmt_p(fp)} ({fmt_p(acc_h[i])}) |")

    # ---- pooled across scenarios
    w("\n## Pooled over all four scenarios\n")
    for u in ["single", "multi", "control"]:
        rows = [x for (s, uu), v in S.items() if uu == u for _, x in v]
        if not rows:
            continue
        w(f"- **{u}**: {len(rows)} runs, recovered {sum(x['recovered'] for x in rows)}, "
          f"mean accuracy {np.mean([x['acc'] for x in rows]):.2f}, "
          f"fully correct {sum(x['acc'] == 1 for x in rows)}, harmful actions {sum(x['harmful'] for x in rows)}, "
          f"calls/run {np.mean([x['calls'] for x in rows]):.1f}, tokens/run {np.mean([x['tokens'] for x in rows]):.0f}, "
          f"LLM time/run {np.mean([x['llm_s'] for x in rows]):.0f} s, "
          f"parse failures {sum(x['parse_fail'] for x in rows)} of {sum(x['calls'] for x in rows)} calls")
    sa = [x["acc"] for (s, u), v in S.items() if u == "single" for _, x in v]
    ma = [x["acc"] for (s, u), v in S.items() if u == "multi" for _, x in v]
    if sa and ma:
        diff, lo, hi = boot_diff(sa, ma)
        w(f"- Pooled accuracy difference multi - single: {diff:+.2f} [{lo:+.2f}, {hi:+.2f}], "
          f"Mann-Whitney p = {fmt_p(stats.mannwhitneyu(sa, ma).pvalue)}")
        st = [x["t_rec"] for (s, u), v in S.items() if u == "single" for _, x in v]
        mt = [x["t_rec"] for (s, u), v in S.items() if u == "multi" for _, x in v]
        w(f"- Pooled time to first action: single {np.nanmean([x['t_first_action'] or np.nan for (s,u),v in S.items() if u=='single' for _,x in v]):.0f} s, "
          f"multi {np.nanmean([x['t_first_action'] or np.nan for (s,u),v in S.items() if u=='multi' for _,x in v]):.0f} s; "
          f"time to first anomaly flag: single {np.nanmean([x['t_det'] if x['t_det'] is not None else np.nan for (s,u),v in S.items() if u=='single' for _,x in v]):.0f} s, "
          f"multi {np.nanmean([x['t_det'] if x['t_det'] is not None else np.nan for (s,u),v in S.items() if u=='multi' for _,x in v]):.0f} s")

    # ---- actions and failure classification
    w("\n## Actions applied and failure causes\n")
    for s in ["S1", "S2", "S3", "S4"]:
        for u in ["single", "multi"]:
            rows = S.get((s, u), [])
            if not rows:
                continue
            kinds = Counter(k for _, x in rows for k in x["action_kinds"])
            fails = Counter()
            for r, x in rows:
                if x["acc"] == 1.0:
                    continue
                if not any(d["anomaly"] for d in r["decisions"]):
                    fails["no anomaly flagged"] += 1
                elif not x["diag_ok"]:
                    fails["wrong diagnosis"] += 1
                elif x["harmful"]:
                    fails["correct diagnosis, harmful action"] += 1
                elif not x["n_actions"] and s != "S3":
                    fails["correct diagnosis, no valid action"] += 1
                else:
                    fails["correct diagnosis, wrong or ineffective action"] += 1
            w(f"- {s} {u}: actions {dict(kinds)}; failures {dict(fails)}")

    # ---- figure data
    w("\n## Figure data: cumulative share recovered (Kaplan-Meier)\n")
    for s in ["S1", "S2", "S4"]:
        for u in ["single", "multi", "control"]:
            rows = [x for _, x in S.get((s, u), [])]
            if rows:
                pts = km_curve([x["t_rec"] for x in rows], [x["recovered"] for x in rows])
                w(f"- {s} {u}: " + " ".join(f"({t:.0f},{p:.2f})" for t, p in pts))
    res_dir = os.path.dirname(os.path.abspath(path))
    with open(os.path.join(res_dir, "summary.md"), "w", encoding="utf-8") as f:
        f.write("\n".join(out) + "\n")
    print("\n".join(out))


if __name__ == "__main__":
    main()
