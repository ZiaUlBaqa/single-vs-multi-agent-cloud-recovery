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
| Mean DQ [95% CI] | 0.405 [0.400, 0.412] | 0.546 [0.526, 0.564] | 0.542 [0.516, 0.566] | 0.507 [0.463, 0.547] |
| SD DQ | 0.035 | 0.105 | 0.136 | 0.233 |
| DQ > 0.5 | 2/116 | 88/116 | 79/116 | 84/116 |
| Mean T2U s [95% CI] | 9.7 [9.3, 10.2] | 9.7 [9.3, 10.1] | 10.8 [10.4, 11.1] | 33.4 [32.3, 34.6] |
| LLM calls / trial | 1 | 1 | 1 | 3 |
| Prompt + output tokens / trial | 448 | 448 | 537 | 1781 |

Pairwise (Mann-Whitney U, Holm within metric):
- A0 vs A1 (default actions removed, same raw text): DQ +0.141 [0.120, 0.160], Cliff's delta 0.91, p < 1e-36.
- A1 vs A2 (prompt content): DQ -0.004 [-0.035, 0.028], p = 1.0.
- A2 vs A3 (decomposition): DQ -0.036 [-0.086, 0.012], p = 1.0; T2U +22.7 s [21.5, 23.9], Cliff's delta 1.00.

Interpretation
- A0 replicates the published C2 (0.405 vs 0.400 in our upstream run; 2/116 actionable vs the paper's 2/115).
- The low C2 score is an artefact of the upstream parser, which only accepts "-" or "*" bullets after
  "ACTIONS:". TinyLlama mostly answers with numbered or unlabelled lists, so the parser falls back to
  fixed default actions that score 0.400. With the same model output and a tolerant parser, DQ rises to 0.546.
- When the multi-agent pipeline actually generates its actions (A3), it does not score higher than a
  single call with the same instructions (A2). It is about three times slower and uses about three
  times the tokens, and its DQ is more variable (SD 0.233 vs 0.136).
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
