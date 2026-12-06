# Closed-loop recovery experiment: results

63 runs from `runs.jsonl`.

## Main results per scenario and setup

| Scenario | Setup | n | Recovered | Mean T_rec s (recovered) | KM median T_rec s | Mean accuracy | Fully correct | Detection | Diagnosis | Harmful actions | Calls/run | Tokens/run | LLM s/run |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| S1 | single | 7 | 0/7 | - | >300 | 0.00 | 0 | 7/7 | 2/7 | 0 | 4.3 | 4981 | 124 |
| S1 | multi | 5 | 0/5 | - | >300 | 0.00 | 0 | 5/5 | 4/5 | 0 | 12.6 | 11861 | 142 |
| S1 | control | 4 | 0/4 | - | >300 | 0.00 | 0 | - | - | - | - | - | - |
| S2 | single | 7 | 5/7 | 143 (SD 42) | 167 | 0.71 | 5 | 7/7 | 4/7 | 2 | 2.9 | 3099 | 78 |
| S2 | multi | 5 | 0/5 | - | >300 | 0.00 | 0 | 5/5 | 2/5 | 5 | 10.0 | 8945 | 113 |
| S2 | control | 4 | 0/4 | - | >300 | 0.00 | 0 | - | - | - | - | - | - |
| S3 | single | 6 | 6/6 | 180 (SD 0) | 180 | 0.50 | 3 | 6/6 | 3/6 | 0 | 3.2 | 2696 | 70 |
| S3 | multi | 7 | 7/7 | 174 (SD 7) | 180 | 0.00 | 0 | 7/7 | 0/7 | 0 | 7.0 | 2974 | 54 |
| S3 | control | 4 | 4/4 | 167 (SD 0) | 167 | - | - | - | - | - | - | - | - |
| S4 | single | 5 | 3/5 | 224 (SD 65) | 299 | 0.30 | 0 | 5/5 | 0/5 | 1 | 3.2 | 3588 | 92 |
| S4 | multi | 6 | 1/6 | 299 | >300 | 0.08 | 0 | 6/6 | 0/6 | 5 | 10.7 | 9154 | 111 |
| S4 | control | 3 | 0/3 | - | >300 | - | - | - | - | - | - | - | - |

## Planned comparisons: single vs. multi-agent (Holm across the four scenarios)

| Scenario | Log-rank p (Holm) | Mann-Whitney p, recovered runs | Cliff's delta T_rec (>0: multi slower) | Accuracy diff multi-single [95% CI] | Cliff's delta accuracy (>0: multi better) | Fisher-Freeman-Halton p (Holm) |
|---|---|---|---|---|---|---|
| S1 | 1.000 (1.000) | n/a | +0.00 | +0.00 [+0.00, +0.00] | +0.00 | 1.000 (1.000) |
| S2 | 0.021 (0.084) | n/a | +0.71 | -0.71 [-1.00, -0.29] | -0.71 | 0.027 (0.109) |
| S3 | 0.405 (0.809) | 0.366 | -0.33 | -0.50 [-0.83, -0.17] | -0.50 | 0.070 (0.211) |
| S4 | 0.139 (0.418) | n/a | +0.47 | -0.22 [-0.50, +0.07] | -0.43 | 0.244 (0.488) |

## Pooled over all four scenarios

- **single**: 25 runs, recovered 14, mean accuracy 0.38, fully correct 8, harmful actions 3, calls/run 3.4, tokens/run 3627, LLM time/run 92 s, parse failures 0 of 85 calls
- **multi**: 23 runs, recovered 8, mean accuracy 0.02, fully correct 0, harmful actions 10, calls/run 9.8, tokens/run 7816, LLM time/run 101 s, parse failures 0 of 226 calls
- **control**: 15 runs, recovered 4, mean accuracy 0.00, fully correct 0, harmful actions 0, calls/run 0.0, tokens/run 0, LLM time/run 0 s, parse failures 0 of 0 calls
- Pooled accuracy difference multi - single: -0.36 [-0.54, -0.18], Mann-Whitney p = 0.001
- Pooled time to first action: single 74 s, multi 91 s; time to first anomaly flag: single 56 s, multi 56 s

## Actions applied and failure causes

- S1 single: actions {'restart': 11, 'scale': 3, 'set_memory_limit': 3}; failures {'wrong diagnosis': 5, 'correct diagnosis, wrong or ineffective action': 2}
- S1 multi: actions {'restart': 5, 'set_memory_limit': 4, 'rollback': 1}; failures {'correct diagnosis, wrong or ineffective action': 4, 'wrong diagnosis': 1}
- S2 single: actions {'set_memory_limit': 8, 'restart': 2, 'scale': 2}; failures {'correct diagnosis, harmful action': 1, 'wrong diagnosis': 1}
- S2 multi: actions {'scale': 8, 'set_memory_limit': 5}; failures {'wrong diagnosis': 3, 'correct diagnosis, harmful action': 1, 'correct diagnosis, wrong or ineffective action': 1}
- S3 single: actions {'scale': 2, 'restart': 6, 'set_memory_limit': 1}; failures {'wrong diagnosis': 3}
- S3 multi: actions {'scale': 4, 'set_memory_limit': 5, 'restart': 1}; failures {'wrong diagnosis': 7}
- S4 single: actions {'scale': 2, 'restart': 5, 'set_memory_limit': 4}; failures {'wrong diagnosis': 5}
- S4 multi: actions {'scale': 8, 'restart': 3, 'rollback': 1, 'set_memory_limit': 4}; failures {'wrong diagnosis': 6}

## Figure data: cumulative share recovered (Kaplan-Meier)

- S1 single: (0,0.00)
- S1 multi: (0,0.00)
- S1 control: (0,0.00)
- S2 single: (0,0.00) (114,0.14) (114,0.29) (114,0.43) (167,0.57) (206,0.71)
- S2 multi: (0,0.00)
- S2 control: (0,0.00)
- S4 single: (0,0.00) (180,0.20) (193,0.40) (299,0.60)
- S4 multi: (0,0.00) (299,0.17)
- S4 control: (0,0.00)
