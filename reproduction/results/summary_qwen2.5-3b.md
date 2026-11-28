| Condition | n | Parsed | Mean DQ [95% CI] | SD DQ | DQ > 0.5 | Mean T2U s [95% CI] | Median T2U s | Calls | Unique action sets |
|---|---|---|---|---|---|---|---|---|---|
| A0 | 116 | 116/116 | 0.718 [0.704, 0.731] | 0.073 | 116/116 | 9.1 [8.7, 9.5] | 9.7 | 1 | 116 |
| A1 | 116 | 116/116 | 0.728 [0.716, 0.740] | 0.067 | 116/116 | 9.1 [8.7, 9.6] | 9.6 | 1 | 116 |
| A2 | 116 | 116/116 | 0.755 [0.745, 0.765] | 0.056 | 116/116 | 19.0 [18.3, 19.7] | 19.1 | 1 | 116 |
| A3 | 116 | 116/116 | 0.749 [0.737, 0.759] | 0.060 | 116/116 | 65.5 [63.2, 67.7] | 66.3 | 3 | 116 |

Upstream trials that used the evaluator fallback: 0

**DQ**

| Comparison | Isolates | Mean difference [95% CI] | Cliff's delta | p (Holm) |
|---|---|---|---|---|
| A0 vs A1 | parser defaults removed | +0.010 [-0.008, 0.028] | +0.08 | 0.63 |
| A1 vs A2 | prompt with diagnosis and risk | +0.027 [0.011, 0.043] | +0.24 | 0.0045 |
| A2 vs A3 | decomposition | -0.007 [-0.022, 0.008] | -0.05 | 0.63 |

**T2U (s)**

| Comparison | Isolates | Mean difference [95% CI] | Cliff's delta | p (Holm) |
|---|---|---|---|---|
| A0 vs A1 | parser defaults removed | +0.0 [-0.6, 0.6] | +0.02 | 0.76 |
| A1 vs A2 | prompt with diagnosis and risk | +9.8 [9.0, 10.6] | +0.97 | 3.5e-37 |
| A2 vs A3 | decomposition | +46.6 [44.2, 49.0] | +1.00 | 4.5e-39 |

