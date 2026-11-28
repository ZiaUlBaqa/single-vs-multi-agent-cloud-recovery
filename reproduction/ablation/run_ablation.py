"""Ablation runner for the MyAntFarm.ai single- vs multi-agent comparison.

Calls Ollama directly so that every condition shares the same model, sampling
options, incident context and action parser, and so that raw model output is
kept for inspection. Results are appended to a JSON Lines file, one record per
trial, which makes interrupted runs resumable.

Conditions
  A0  upstream C2 prompt, upstream C2 parser (with its default actions)
  A1  upstream C2 prompt, common parser, no default actions
  A2  single call carrying the diagnosis, remediation and risk instructions
  A3  three sequential calls: diagnosis -> remediation -> risk
"""

import argparse
import json
import random
import re
import time
import urllib.error
import urllib.request
from pathlib import Path

CONTEXT = """Incident: Authentication service experiencing 500 errors after deployment

Telemetry:
- Error rate: 45%
- Affected endpoints: /api/v1/login, /api/v1/token/refresh
- Current deployment: v2.4.0
- Previous stable version: v2.3.0
- Database connections: 340/400 (85% utilization)
- Response time (p95): 2400ms (baseline: 180ms)

What is the root cause and what actions should be taken?"""

# Verbatim from services/copilot/main.py (upstream commit 97ba490).
PROMPT_C2 = """Analyze this incident briefly:

{context}

Provide:
1. One sentence summary
2. Two specific actions

Format:
SUMMARY: [sentence]
ACTIONS:
- [action 1]
- [action 2]"""

ACTIONS_FORMAT = """Format:
ACTIONS:
- [action 1]
- [action 2]
- [action 3]"""

PROMPT_SINGLE = """You are handling a production incident.

{context}

Do the following:
1. State the most likely root cause in one sentence.
2. Give up to three remediation actions. Be specific: name the service, the
   version and the command where possible.
3. Assess the risk of the remediation in one sentence.

Format:
ROOT CAUSE: [sentence]
ACTIONS:
- [action 1]
- [action 2]
- [action 3]
RISK: [sentence]"""

PROMPT_DIAGNOSE = """You are diagnosing a production incident.

{context}

State the most likely root cause in one sentence.

Format:
ROOT CAUSE: [sentence]"""

PROMPT_PLAN = """You are planning remediation for a production incident.

{context}

Diagnosis from the previous step:
{diagnosis}

Give up to three remediation actions. Be specific: name the service, the
version and the command where possible.

""" + ACTIONS_FORMAT

PROMPT_RISK = """You are assessing the risk of a remediation plan.

{context}

Proposed actions:
{plan}

Assess the risk of this plan in one sentence.

Format:
RISK: [sentence]"""

CONDITIONS = ("A0", "A1", "A2", "A3")
BULLET = re.compile(r"^\s*(?:[-*•]|\d+[.)])\s+(.*\S)")
PLACEHOLDER = re.compile(r"^\[\s*action\s*\d\s*\]\s*(?:\([^)]{0,15}\))?\s*:?\s*", re.IGNORECASE)
LABELLED = re.compile(r"^([^:]{1,40}):(.*)$")
TOKEN = re.compile(r"[a-z0-9]+")
CONTEXT_TOKENS = set(TOKEN.findall(CONTEXT.lower()))


def _context_share(text):
    tokens = TOKEN.findall(text.lower())
    return sum(t in CONTEXT_TOKENS for t in tokens) / len(tokens) if tokens else 1.0


def clean_action(line):
    """Strip a copied "[action N]:" prefix and return None if the rest restates the context.

    A line is a restatement if nearly all of its words come from the incident
    context, or if it has the form "label: value" with a short label and the
    value does.
    """
    line = PLACEHOLDER.sub("", line).strip()
    if len(line) <= 5:
        return None
    m = LABELLED.match(line)
    if m and m.group(2).strip() and _context_share(m.group(2)) >= 0.9:
        return None
    if _context_share(line) >= 0.9:
        return None
    return line


def parse_upstream(text):
    """Copy of the C2 parser in services/copilot/main.py, defaults included."""
    if not text or len(text) < 20:
        return ["Rollback recent deployment", "Check system logs and metrics"], "service_fallback"
    actions = []
    if "ACTIONS:" in text:
        for line in text.split("ACTIONS:")[1].strip().split("\n"):
            line = line.strip()
            if line and (line.startswith("-") or line.startswith("*")):
                action = line.lstrip("-*").strip()
                if len(action) > 5:
                    actions.append(action)
    if not actions:
        return ["Investigate recent changes", "Review system metrics"], "parser_default"
    return actions[:3], "parsed"


def parse_common(text):
    """Bulleted or numbered lines after ACTIONS:, or anywhere if the label is missing.

    Placeholders copied from the prompt and restated telemetry are discarded.
    """
    if not text:
        return [], "empty"
    body = re.split(r"ACTIONS?\s*:", text, maxsplit=1, flags=re.IGNORECASE)
    labelled = len(body) == 2
    section = re.split(r"\n\s*RISK\s*:", body[-1], maxsplit=1, flags=re.IGNORECASE)[0]
    # A top-level bullet and the more deeply indented lines under it form one
    # action, so a bold heading with sub-points is not split into several.
    items, base, in_fence = [], None, False
    for line in section.splitlines():
        if line.lstrip().startswith("```"):
            in_fence = not in_fence
            continue
        if in_fence or not line.strip():
            continue
        indent = len(line) - len(line.lstrip())
        m = BULLET.match(line)
        if m and (base is None or indent <= base):
            base = indent if base is None else base
            items.append([m.group(1)])
        elif items and indent > base:
            items[-1].append(m.group(1) if m else line.strip())
    actions = []
    for parts in items:
        action = clean_action(" ".join(parts).replace("**", ""))
        if action:
            actions.append(action)
    if not actions:
        return [], "unparsed"
    return actions[:3], "parsed" if labelled else "parsed_unlabelled"


def generate(url, model, prompt, options, timeout):
    payload = json.dumps({"model": model, "prompt": prompt, "stream": False,
                          "options": options}).encode()
    req = urllib.request.Request(f"{url}/api/generate", data=payload,
                                 headers={"Content-Type": "application/json"})
    t0 = time.perf_counter()
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            body = json.load(resp)
        return {"text": body.get("response", ""), "error": None,
                "seconds": time.perf_counter() - t0,
                "prompt_tokens": body.get("prompt_eval_count"),
                "output_tokens": body.get("eval_count")}
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        return {"text": "", "error": repr(exc), "seconds": time.perf_counter() - t0,
                "prompt_tokens": None, "output_tokens": None}


def run_trial(condition, args, seed):
    options = {"temperature": args.temperature, "num_predict": args.max_tokens, "seed": seed}

    def call(prompt):
        return generate(args.url, args.model, prompt, options, args.timeout)

    t0 = time.perf_counter()
    if condition in ("A0", "A1"):
        calls = [call(PROMPT_C2.format(context=CONTEXT))]
        parser = parse_upstream if condition == "A0" else parse_common
        actions, status = parser(calls[0]["text"])
    elif condition == "A2":
        calls = [call(PROMPT_SINGLE.format(context=CONTEXT))]
        actions, status = parse_common(calls[0]["text"])
    else:
        diag = call(PROMPT_DIAGNOSE.format(context=CONTEXT))
        plan = call(PROMPT_PLAN.format(context=CONTEXT, diagnosis=diag["text"].strip()))
        risk = call(PROMPT_RISK.format(context=CONTEXT, plan=plan["text"].strip()))
        calls = [diag, plan, risk]
        actions, status = parse_common(plan["text"])
    elapsed = time.perf_counter() - t0

    return {"condition": condition, "seed": seed, "t2u": elapsed, "actions": actions,
            "parse_status": status, "n_calls": len(calls),
            "errors": [c["error"] for c in calls if c["error"]],
            "prompt_tokens": sum(c["prompt_tokens"] or 0 for c in calls),
            "output_tokens": sum(c["output_tokens"] or 0 for c in calls),
            "raw": [c["text"] for c in calls]}


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--url", default="http://localhost:11434")
    ap.add_argument("--model", default="tinyllama")
    ap.add_argument("--trials", type=int, default=116)
    ap.add_argument("--conditions", default=",".join(CONDITIONS))
    ap.add_argument("--temperature", type=float, default=0.7)
    ap.add_argument("--max-tokens", type=int, default=512)
    ap.add_argument("--timeout", type=float, default=300.0)
    ap.add_argument("--base-seed", type=int, default=42)
    ap.add_argument("--out", type=Path, required=True)
    args = ap.parse_args()

    conditions = args.conditions.split(",")
    unknown = set(conditions) - set(CONDITIONS)
    if unknown:
        ap.error(f"unknown conditions: {sorted(unknown)}")

    done = set()
    if args.out.exists():
        for line in args.out.read_text(encoding="utf-8").splitlines():
            rec = json.loads(line)
            done.add((rec["condition"], rec["trial"]))
    args.out.parent.mkdir(parents=True, exist_ok=True)

    # The same seed is used for trial i in every condition, and the order of
    # conditions within a trial is shuffled to spread any drift over time.
    order_rng = random.Random(args.base_seed)
    with args.out.open("a", encoding="utf-8") as fh:
        for i in range(args.trials):
            order = conditions[:]
            order_rng.shuffle(order)
            for cond in order:
                if (cond, i) in done:
                    continue
                rec = run_trial(cond, args, args.base_seed + i)
                rec.update(trial=i, model=args.model, order=order.index(cond))
                fh.write(json.dumps(rec) + "\n")
                fh.flush()
                print(f"{cond} {i:03d} {rec['t2u']:6.1f}s {rec['parse_status']}", flush=True)


if __name__ == "__main__":
    main()
