# Reproduction findings (upstream commit 97ba490)

Verified from code, no LLM run needed.

## G3 confirmed: C3 output is not model-driven
- `services/multiagent/main.py`: the 3 actions are a hardcoded list
  ("Rollback auth-service deployment to v2.3.0", "Verify database connection pool configuration",
  "Monitor error rates for 5 minutes"). LLM outputs (diagnosis, risk) are never scored.
- Scoring these with `dq_scorer_v2.py` gives V=1.0, S=0.5567, R=0.4167, DQ=0.692 – exactly the paper's C3 values.
  So C3 std DQ = 0 and 116/116 actionable are by construction.

## Code differs from the paper's description of C3
- Paper: 3 sequential agents (diagnose -> plan -> assess risk). Code: 2 *parallel* calls (diagnosis, risk), no planner;
  context truncated to 200 chars.

## G1 needs revision
- The evaluator's incident context (`run_evaluation.py`, `to_context`) includes "Previous stable version: v2.3.0",
  and C2 receives the full context. The draft's claim that only C3 sees v2.3.0 does not hold for the code.
- C3 agents receive `context[:200]`, which ends at "- Current deployment: v2.4.0
- Previo". They never see v2.3.0,
  the database utilisation or the latency figures. The information asymmetry runs the other way.

## C2 scoring
- If C2 output can't be parsed, defaults are ["Investigate recent changes", "Review system metrics"] -> DQ = 0.400.
  Paper's C2 mean 0.403 implies almost every C2 trial scored at/near this floor.
- Service fallback (C2 copilot): ["Rollback recent deployment", "Check system logs and metrics"] -> DQ = 0.538.

## Evaluator fallbacks fabricate timings
- `services/evaluator/run_evaluation.py`: if all retries fail, C2 T2U = gauss(79,5) and C3 T2U = gauss(50,3.5)
  with hand-written actions. C1 T2U = gauss(120,6.5) (simulated, as the paper says).
- Must count `fallback: true` trials in any run.

## Quick test (2026-11-28, 3 trials/condition, Ryzen 7 5825U, Docker 8 GB, ollama 0.1.32, tinyllama)
| trial | T2U s | DQ | actions |
|---|---|---|---|
| C1 x3 | 118.9–119.3 (simulated) | 0.0 | none |
| C2 x3 | 8.1–12.3 | 0.400 | parser defaults ("Investigate recent changes", "Review system metrics") |
| C3 x3 | 5.0–7.0 | 0.692 | hardcoded list |
- No `fallback` trials. C2 summary was also the default ("Service degradation detected"): TinyLlama's text never parsed.
- Raw LLM text is NOT saved by either service, so C2 failures can't be inspected without patching the code.
- Whole quick test took 49 s; T2U is ~5x faster than the paper's ~41 s.

## Full upstream run (2026-11-28, 116 trials/condition)
Raw data: `results/upstream_all_trials.json`; summary: `results/summary_upstream.md`.

| Metric | Paper | Ours |
|---|---|---|
| C1 mean T2U (s) | 120.39 | 120.4 (simulated) |
| C2 mean T2U (s) | 41.61 | 8.6 (median 8.0) |
| C3 mean T2U (s) | 40.31 | 7.1 (median 6.9) |
| C2 mean DQ (SD) | 0.403 (0.023) | 0.400 (0.000) |
| C3 mean DQ (SD) | 0.692 (0.000) | 0.692 (0.000) |
| C2 actionable | 2/115 | 0/116 |
| C3 actionable | 116/116 | 116/116 |
| Evaluator fallbacks | not reported | 0 |
| Wall-clock | 25–30 min | 30.7 min |

- C2: 115/116 trials returned the parser defaults. The one parsed trial copied the prompt's placeholders
  ("[action 1]: Identify root causes of errors ...") and also scored 0.400.
- The DQ values reproduce. The C3 result is a property of the code, not of the model (see above).
- C3 is faster than C2 here because its two calls run in parallel on truncated context.
- The wall-clock time is set mostly by the evaluator's 10 calls/min rate limiter, not by inference.

## Ablation, TinyLlama (2026-11-28, 116 trials/condition, 2 h 3 min, 0 call errors)
Raw data: `results/ablation_tinyllama.jsonl`; summary: `results/summary_tinyllama.md`
(produced with `analyze.py --reparse`, see below).

| | A0 | A1 | A2 | A3 |
|---|---|---|---|---|
| Actions parsed | 2/116 | 114/116 | 112/116 | 98/116 |
| Mean DQ [95% CI] | 0.405 [0.400, 0.412] | 0.548 [0.528, 0.567] | 0.548 [0.521, 0.572] | 0.511 [0.467, 0.552] |
| SD DQ | 0.035 | 0.109 | 0.139 | 0.236 |
| DQ > 0.5 | 2/116 | 87/116 | 81/116 | 85/116 |
| Mean T2U s [95% CI] | 9.7 [9.3, 10.2] | 9.7 [9.3, 10.1] | 10.8 [10.4, 11.1] | 33.4 [32.3, 34.6] |
| LLM calls / trial | 1 | 1 | 1 | 3 |
| Prompt + output tokens / trial | 448 | 448 | 537 | 1781 |

Pairwise (Mann-Whitney U, Holm within metric):
- A0 vs A1 (default actions removed, same raw text): DQ +0.144 [0.122, 0.164], Cliff's delta 0.91, p < 1e-36.
- A1 vs A2 (prompt content): DQ -0.001 [-0.033, 0.032], p = 0.84.
- A2 vs A3 (decomposition): DQ -0.036 [-0.088, 0.012], p = 0.84; T2U +22.7 s [21.5, 23.9], Cliff's delta 1.00.

Interpretation
- A0 replicates the published C2 (0.405 vs 0.400 in our upstream run; 2/116 actionable vs the paper's 2/115).
- The low C2 score is an artefact of the upstream parser, which only accepts "-" or "*" bullets after
  "ACTIONS:". TinyLlama mostly answers with numbered or unlabelled lists, so the parser falls back to
  fixed default actions that score 0.400. With the same model output and a tolerant parser, DQ rises to 0.548.
- When the multi-agent pipeline actually generates its actions (A3), it does not score higher than a
  single call with the same instructions (A2). It is about three times slower and uses about three
  times the tokens, and its DQ is more variable (SD 0.236 vs 0.139).
- The published 0.692 for C3 therefore reflects hardcoded actions, not decomposition.

Seeding check: A0 and A1 share prompt and seed; their raw outputs were identical in 116/116 trials,
so Ollama's seed option makes generation repeatable on this setup.

Parser revision. The first version of the common parser accepted restated telemetry
("Current deployment: v2.4.0") and copied placeholders ("[action 1]") as actions, which inflated A1-A3
(e.g. A1 0.547 with 74/116 actionable). The parser now strips an "[action N]:" prefix and drops lines
whose content comes almost entirely from the incident context. The stored `actions` field in the JSONL
is from the first version; `analyze.py --reparse` re-extracts actions from the stored raw text. An
audit of all 1196 dropped lines found 53 distinct strings, all of them telemetry restatements or bare
placeholders.

Limitations
- DQ is a keyword and token-overlap score against a single reference sentence (gap G2). A human check
  of a sample of A2/A3 outputs is still needed before drawing conclusions about quality.
- One scenario and one 1.1B model. TinyLlama often ignores the requested format, which caps what any
  prompt design can show.

## Ablation, Qwen2.5 3B Instruct (2026-11-28, 116 trials/condition, 3 h 19 min, 0 call errors)
Raw data: `results/ablation_qwen2.5-3b.jsonl`; summary: `results/summary_qwen2.5-3b.md`.

| | A0 | A1 | A2 | A3 |
|---|---|---|---|---|
| Actions parsed | 116/116 | 116/116 | 116/116 | 116/116 |
| Mean DQ [95% CI] | 0.718 [0.704, 0.731] | 0.728 [0.716, 0.740] | 0.755 [0.745, 0.765] | 0.749 [0.737, 0.759] |
| SD DQ | 0.073 | 0.067 | 0.056 | 0.060 |
| DQ > 0.5 | 116/116 | 116/116 | 116/116 | 116/116 |
| Mean T2U s [95% CI] | 9.1 [8.7, 9.5] | 9.1 [8.7, 9.6] | 19.0 [18.3, 19.7] | 65.5 [63.2, 67.7] |
| Prompt + output tokens / trial | 300 | 302 | 481 | 1812 |

Pairwise (Mann-Whitney U, Holm within metric):
- A0 vs A1: DQ +0.010 [-0.008, 0.028], p = 0.63. Qwen follows the format, so the upstream defaults never trigger.
- A1 vs A2: DQ +0.027 [0.011, 0.043], Cliff's delta 0.24, p = 0.0045; T2U +9.8 s.
- A2 vs A3: DQ -0.007 [-0.022, 0.008], p = 0.63; T2U +46.6 s [44.2, 49.0], Cliff's delta 1.00.

Interpretation
- With a model that follows instructions, a single call already reaches DQ 0.72 to 0.76 and every trial
  is actionable. The published C3 score (0.692) is below all four Qwen conditions.
- Asking for diagnosis and risk in the same prompt helps slightly (A1 to A2). Splitting the same
  instructions over three calls (A2 to A3) does not change DQ, while taking 3.4 times as long and
  using 3.8 times the tokens.
- The two models agree: decomposition brings no measurable quality gain on this scenario and a large
  latency and cost penalty.

Parser revision 2 (applies to both models). Qwen often writes each action as a bold heading followed by
indented "Action:" and "Command:" sub-points. The first parser treated each line as an action and kept
the first three, so in 51/116 A3 trials a heading took an action slot and later actions were cut. The
parser now merges a top-level bullet with the more deeply indented lines under it and skips fenced code.
Effect on Qwen A3 vs A2: DQ difference -0.032 [-0.050, -0.014] (p = 0.013) before, -0.007 [-0.022, 0.008]
(p = 0.63) after. TinyLlama values moved by less than 0.01. The apparent A3 deficit with the first parser
was a parsing artefact; this sensitivity is itself a reason not to rely on DQ alone.

Further limitation: merging sub-points makes actions longer, and DQ's token-overlap term rewards
longer actions. Human ratings are needed to check that DQ differences reflect quality.

## Human evaluation

Both authors rated 21 outputs per model (seven each from A1, A2 and A3) blind to condition, using the
rubric in `human_eval/INSTRUCTIONS.md` and the web form in `human_eval/rating_page.html`. Ratings are
in the `sheet_rater*.csv` files; scores come from `python human_eval.py score --outdir <model>`.
Score is the mean of correctness and specificity (0-2) over both raters.

| Model | Correctness agreement / kappa | Specificity agreement / kappa | Spearman (score vs DQ) |
|---|---|---|---|
| TinyLlama | 0.48 / 0.25 | 0.67 / 0.30 | 0.85 (p < 0.001) |
| Qwen2.5 3B | 0.76 / 0.68 | 0.62 / 0.53 | -0.08 (p = 0.72) |

| Model | Condition | Score | Mean DQ | Harmful flags (either rater) |
|---|---|---|---|---|
| TinyLlama | A1 | 0.50 | 0.478 | 2 |
| TinyLlama | A2 | 0.64 | 0.555 | 3 |
| TinyLlama | A3 | 0.61 | 0.433 | 3 |
| Qwen2.5 3B | A1 | 0.82 | 0.734 | 3 |
| Qwen2.5 3B | A2 | 1.82 | 0.760 | 5 |
| Qwen2.5 3B | A3 | 1.82 | 0.736 | 4 |

- DQ tracks human judgement for TinyLlama but not for Qwen2.5. Raters separate Qwen A1 from A2 by 1.0
  points (Mann-Whitney p = 0.003, n = 7 each); DQ separates them by 0.026.
- A2 and A3 have equal human scores for Qwen (p = 0.94), consistent with the DQ result.
- Harmful flags do not agree between raters (1 joint flag out of 21; kappa -0.22 for both models).
  This flag needs a predefined list of harmful actions before it can be used.
