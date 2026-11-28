| Condition | n | Parsed | Mean DQ [95% CI] | SD DQ | DQ > 0.5 | Mean T2U s [95% CI] | Median T2U s | Calls | Unique action sets |
|---|---|---|---|---|---|---|---|---|---|
| A0 | 116 | 2/116 | 0.405 [0.400, 0.412] | 0.035 | 2/116 | 9.7 [9.3, 10.2] | 9.9 | 1 | 3 |
| A1 | 116 | 114/116 | 0.548 [0.528, 0.567] | 0.109 | 87/116 | 9.7 [9.3, 10.1] | 10.0 | 1 | 114 |
| A2 | 116 | 112/116 | 0.548 [0.521, 0.572] | 0.139 | 81/116 | 10.8 [10.4, 11.1] | 10.9 | 1 | 111 |
| A3 | 116 | 98/116 | 0.511 [0.467, 0.552] | 0.236 | 85/116 | 33.4 [32.3, 34.6] | 33.7 | 3 | 99 |
| C1 | 116 | n/a | 0.000 [0.000, 0.000] | 0.000 | 0/116 | 120.4 [119.3, 121.5] | 120.7 | 0 | 1 |
| C2 | 116 | n/a | 0.400 [0.400, 0.400] | 0.000 | 0/116 | 8.6 [8.2, 8.9] | 8.0 | 1 | 2 |
| C3 | 116 | n/a | 0.692 [0.692, 0.692] | 0.000 | 116/116 | 7.1 [6.8, 7.4] | 6.9 | 2 | 1 |

Upstream trials that used the evaluator fallback: 0

**DQ**

| Comparison | Isolates | Mean difference [95% CI] | Cliff's delta | p (Holm) |
|---|---|---|---|---|
| C2 vs C3 | upstream single vs multi | +0.292 [0.292, 0.292] | +1.00 | 1.5e-51 |
| A0 vs A1 | parser defaults removed | +0.144 [0.122, 0.164] | +0.91 | 3.1e-37 |
| A1 vs A2 | prompt with diagnosis and risk | -0.001 [-0.033, 0.032] | +0.06 | 0.84 |
| A2 vs A3 | decomposition | -0.036 [-0.088, 0.012] | +0.04 | 0.84 |

**T2U (s)**

| Comparison | Isolates | Mean difference [95% CI] | Cliff's delta | p (Holm) |
|---|---|---|---|---|
| C2 vs C3 | upstream single vs multi | -1.5 [-1.9, -1.0] | -0.47 | 1.6e-09 |
| A0 vs A1 | parser defaults removed | -0.0 [-0.7, 0.5] | -0.02 | 0.78 |
| A1 vs A2 | prompt with diagnosis and risk | +1.1 [0.5, 1.6] | +0.27 | 0.0009 |
| A2 vs A3 | decomposition | +22.7 [21.5, 23.9] | +1.00 | 5.8e-39 |

