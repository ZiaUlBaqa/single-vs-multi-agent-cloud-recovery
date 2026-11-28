# Reproduction of MyAntFarm.ai

Baseline: P. Drammeh, "Multi-Agent LLM Orchestration Achieves Deterministic, High-Quality
Decision Support for Incident Response", arXiv:2511.15755. Code: https://github.com/Phildram1/myantfarm-ai,
commit `97ba490cf481a647667e77f2bf5f77e989c53ca1`.

Findings from reading the code and from the runs are in [FINDINGS.md](FINDINGS.md).

## Environment

| Component | Version |
|---|---|
| CPU | AMD Ryzen 7 5825U (8 cores, 16 threads), CPU inference |
| RAM | 16 GB host, 8 GB allocated to Docker |
| OS | Windows 11 Pro 10.0.26200, Docker Desktop (WSL2 backend) |
| Docker / Compose | 29.1.3 / 2.40.3 |
| Ollama | 0.1.32 (image pinned by upstream) |
| Model | `tinyllama:latest`, Ollama ID 2644915ede35 (637 MB) |
| Python (analysis) | 3.13.5, numpy 2.2.6, scipy 1.15.3 |

## 1. Upstream run, as published

```sh
git clone https://github.com/Phildram1/myantfarm-ai external/myantfarm-ai
git -C external/myantfarm-ai checkout 97ba490cf481a647667e77f2bf5f77e989c53ca1
cd external/myantfarm-ai
docker compose up -d --build
docker exec myantfarm_ollama ollama pull tinyllama
docker exec myantfarm_evaluator python run_evaluation.py
```

The evaluator writes `results/all_trials.json` (116 trials each for C1, C2 and C3). A copy of our run
is kept in `results/upstream_all_trials.json`.

## 2. Ablation

`ablation/run_ablation.py` calls Ollama directly, with the same model, temperature (0.7), output limit
(512 tokens) and incident context for every condition. Trial *i* uses seed 42 + *i* in every condition,
and the order of conditions within a trial is shuffled. Raw model output is stored with each trial.

| ID | Condition | Isolates |
|---|---|---|
| A0 | Upstream C2 prompt and parser, including its default actions | Replicates C2 |
| A1 | Upstream C2 prompt, common parser, no default actions | Effect of the default actions |
| A2 | One call with the diagnosis, remediation and risk instructions | Prompt content |
| A3 | Three sequential calls: diagnosis, remediation, risk | Decomposition (A2 vs A3) |

Upstream C3 serves as the published multi-agent condition; its actions are fixed in code, so it is
not re-implemented here.

```sh
python -m venv .venv
.venv/Scripts/python -m pip install -r reproduction/ablation/requirements.txt
cd reproduction/ablation
python run_ablation.py --model tinyllama --trials 116 --out ../results/ablation_tinyllama.jsonl
../../.venv/Scripts/python analyze.py --ablation ../results/ablation_tinyllama.jsonl \
    --upstream ../results/upstream_all_trials.json --out ../results/summary_tinyllama.md --reparse
```

The runner appends to its output file and skips trials already recorded, so an interrupted run can be
restarted with the same command. Do not run it alongside the upstream evaluator: both share the
Ollama container and the timings would interfere.

`dq_scorer_v2.py` is copied unchanged from upstream (MIT licence, see `LICENSE.myantfarm`).

## 3. Second model: Qwen2.5 3B Instruct

Served by a separate, pinned Ollama container so the upstream image stays untouched:

```sh
docker run -d --name ablation_ollama -p 11435:11434 -v ablation_ollama_models:/root/.ollama ollama/ollama:0.5.7
```

`ollama pull qwen2.5:3b` failed repeatedly on this machine (TLS handshake timeouts from inside Docker
to the registry's blob storage), so the weights were taken from the official GGUF release and
imported with an explicit chat template:

| Item | Value |
|---|---|
| Source | https://huggingface.co/Qwen/Qwen2.5-3B-Instruct-GGUF, `qwen2.5-3b-instruct-q4_k_m.gguf` |
| SHA-256 | `626b4a6678b86442240e33df819e00132d3ba7dddfe1cdc4fbb18e0a9615c62d` (matches the published LFS hash) |
| Size | 2,104,932,768 bytes |
| Modelfile | `ablation/Modelfile.qwen2.5-3b-instruct` (ChatML template with Qwen's default system message) |

Ollama 0.5.7 did not pick up a chat template from the GGUF metadata (`{{ .Prompt }}` only), which is
why the template is set by hand.

```sh
docker cp qwen2.5-3b-instruct-q4_k_m.gguf ablation_ollama:/tmp/q.gguf
docker cp ablation/Modelfile.qwen2.5-3b-instruct ablation_ollama:/tmp/Modelfile
docker exec ablation_ollama ollama create qwen2.5-3b-instruct -f /tmp/Modelfile
cd ablation
python run_ablation.py --url http://localhost:11435 --model qwen2.5-3b-instruct --trials 116 \
    --out ../results/ablation_qwen2.5-3b.jsonl
```

On Git Bash for Windows, set `MSYS_NO_PATHCONV=1` before the `docker exec` lines, otherwise the
container paths are rewritten.
