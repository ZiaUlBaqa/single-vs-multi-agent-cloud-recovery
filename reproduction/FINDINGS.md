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
