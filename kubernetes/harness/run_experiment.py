"""Closed-loop recovery experiment: single agent vs. multi-agent vs. no-agent control on kind.

Each run: reset the cluster to a healthy baseline, inject one fault, start the agent loop (or nothing,
for the control) and stop when the health check passes for three consecutive samples or the timeout
expires. A fixed observation window then checks that health holds. Every observation, model call,
action and health sample is written to a JSON-lines log so the analysis can be redone from raw data.

Usage:
  python run_experiment.py --reps 20 --out ../results/runs.jsonl
  python run_experiment.py --pilot          # 1 rep of every scenario and setup
"""
import argparse
import json
import os
import random
import re
import subprocess
import threading
import time
import urllib.parse
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
APP_YAML = os.path.join(HERE, "..", "cluster", "app.yaml")
CTX = ["--context", "kind-recovery"]
NS = "shop"
PROM = os.environ.get("PROM_URL", "http://localhost:9090")
OLLAMA = os.environ.get("OLLAMA_URL", "http://localhost:11435")
MODEL = os.environ.get("MODEL", "qwen2.5-3b-instruct")

TIMEOUT = 300           # s from injection to confirmed health
POLL = 5                # s between health samples
CONSEC = 3              # consecutive healthy samples needed
WINDOW = 60             # s observation window after confirmed health
MAX_ACTIONS = 3         # actions an agent may apply in one run
POST_ACTION_WAIT = 30   # s to wait for an action to take effect before observing again
CHAOS_SECONDS = 120     # duration of the network-delay fault
ERR_MAX = 0.05          # health: error rate below 5%
LAT_FACTOR = 3.0        # health: p95 below 3x baseline ...
LAT_FLOOR = 0.05        # ... and never stricter than 50 ms
TEMPERATURE = 0.7
NUM_PREDICT = 512

SCENARIOS = ["S1", "S2", "S3", "S4"]
SETUPS = ["single", "multi", "control"]


# ----------------------------------------------------------------------------- shell helpers
def kubectl(*args, input_text=None, check=True, timeout=120):
    r = subprocess.run(["kubectl", *CTX, *args], input=input_text, capture_output=True, text=True,
                       timeout=timeout)
    if check and r.returncode != 0:
        raise RuntimeError(f"kubectl {' '.join(args)} failed: {r.stderr.strip()}")
    return r.stdout


def prom(query):
    url = PROM + "/api/v1/query?" + urllib.parse.urlencode({"query": query})
    with urllib.request.urlopen(url, timeout=10) as r:
        d = json.load(r)
    return d["data"]["result"]


def prom_scalar(query):
    res = prom(query)
    if not res:
        return None
    v = float(res[0]["value"][1])
    return None if v != v else v  # NaN -> None


# ----------------------------------------------------------------------------- health
def health_sample(baseline_p95):
    err = prom_scalar('(sum(rate(http_requests_total{service="frontend",code!="200"}[20s])) or vector(0)) / '
                      'sum(rate(http_requests_total{service="frontend"}[20s]))')
    p95 = prom_scalar('histogram_quantile(0.95, sum by (le) '
                      '(rate(http_request_duration_seconds_bucket{service="frontend"}[20s])))')
    ready, spec = {}, {}
    for r in prom('kube_deployment_status_replicas_ready{namespace="shop"}'):
        ready[r["metric"]["deployment"]] = float(r["value"][1])
    for r in prom('kube_deployment_spec_replicas{namespace="shop"}'):
        spec[r["metric"]["deployment"]] = float(r["value"][1])
    lat_limit = max(LAT_FACTOR * baseline_p95, LAT_FLOOR)
    pods_ok = all(spec.get(d, 0) >= 1 and ready.get(d, 0) == spec.get(d) for d in ("backend", "frontend"))
    backend_ok = spec.get("backend", 0) >= 1 and ready.get("backend", 0) == spec.get("backend")
    ok = pods_ok and err is not None and err < ERR_MAX and p95 is not None and p95 < lat_limit
    return {"t": time.time(), "ok": ok, "err": err, "p95": p95, "ready": ready, "spec": spec,
            "backend_ok": backend_ok}


class HealthMonitor(threading.Thread):
    """Samples health every POLL seconds from injection until the run ends."""

    def __init__(self, baseline_p95, t0):
        super().__init__(daemon=True)
        self.baseline = baseline_p95
        self.t0 = t0
        self.samples = []
        self.confirmed = threading.Event()
        self.t_h = None
        self.stop_flag = threading.Event()

    def run(self):
        streak = 0
        while not self.stop_flag.is_set():
            try:
                s = health_sample(self.baseline)
            except Exception as e:  # Prometheus hiccup: count as unhealthy
                s = {"t": time.time(), "ok": False, "error": str(e)}
            self.samples.append(s)
            streak = streak + 1 if s["ok"] else 0
            if streak >= CONSEC and not self.confirmed.is_set():
                self.t_h = s["t"]
                self.confirmed.set()
            time.sleep(POLL)


# ----------------------------------------------------------------------------- observations
def _by_pod(query, value=True):
    out = {}
    for r in prom(query):
        pod = r["metric"].get("pod", "")
        out.setdefault(pod, []).append(r["metric"] if not value else float(r["value"][1]))
    return out


def observe(baseline_p95, since):
    """Text snapshot of Prometheus metrics and recent Kubernetes events, given to every agent."""
    lines = []
    rps = prom_scalar('sum(rate(http_requests_total{service="frontend"}[20s]))')
    err = prom_scalar('(sum(rate(http_requests_total{service="frontend",code!="200"}[20s])) or vector(0)) / '
                      'sum(rate(http_requests_total{service="frontend"}[20s]))')
    p95 = prom_scalar('histogram_quantile(0.95, sum by (le) '
                      '(rate(http_request_duration_seconds_bucket{service="frontend"}[20s])))')
    bp95 = prom_scalar('histogram_quantile(0.95, sum by (le) '
                       '(rate(http_request_duration_seconds_bucket{service="backend"}[20s])))')
    fmt = lambda v, f: "n/a" if v is None else f(v)
    lines.append("Frontend (user-facing): request rate %s/s, error rate %s, p95 latency %s (normal: %.0f ms)" % (
        fmt(rps, lambda v: "%.1f" % v), fmt(err, lambda v: "%.0f%%" % (100 * v)),
        fmt(p95, lambda v: "%.0f ms" % (1000 * v)), 1000 * baseline_p95))
    lines.append("Backend: p95 latency of /work %s" % fmt(bp95, lambda v: "%.0f ms" % (1000 * v)))
    ready = {r["metric"]["deployment"]: int(float(r["value"][1]))
             for r in prom('kube_deployment_status_replicas_ready{namespace="shop"}')}
    spec = {r["metric"]["deployment"]: int(float(r["value"][1]))
            for r in prom('kube_deployment_spec_replicas{namespace="shop"}')}
    restarts = _by_pod('kube_pod_container_status_restarts_total{namespace="shop"}')
    waiting = {p: [m["reason"] for m in ms] for p, ms in
               _by_pod('kube_pod_container_status_waiting_reason{namespace="shop"} == 1', value=False).items()}
    lastterm = {p: [m["reason"] for m in ms] for p, ms in
                _by_pod('kube_pod_container_status_last_terminated_reason{namespace="shop"} == 1',
                        value=False).items()}
    mem = _by_pod('sum by (pod) (container_memory_working_set_bytes{namespace="shop",container!="",container!="POD"})')
    cpu = _by_pod('sum by (pod) (rate(container_cpu_usage_seconds_total{namespace="shop",container!="",container!="POD"}[20s]))')
    lim = _by_pod('kube_pod_container_resource_limits{namespace="shop",resource="memory"}')
    exitcode = _by_pod('kube_pod_container_status_last_terminated_exitcode{namespace="shop"}')
    live = set(_by_pod('kube_pod_info{namespace="shop"}'))  # pods that still exist
    for dep in ("frontend", "backend"):
        lines.append(f"Deployment {dep}: {ready.get(dep, 0)}/{spec.get(dep, 0)} replicas ready")
        for pod in sorted(live):
            if not pod.startswith(dep + "-"):
                continue
            parts = [f"restarts {int(sum(restarts.get(pod, [0])))}"]
            if pod in waiting:
                parts.append("waiting: " + ",".join(waiting[pod]))
            if pod in lastterm:
                code = f" (exit code {int(exitcode[pod][0])})" if pod in exitcode else ""
                parts.append("last termination: " + ",".join(lastterm[pod]) + code)
            if pod in mem:
                parts.append("memory %.0f Mi" % (mem[pod][0] / 2**20))
            if pod in lim:
                parts.append("memory limit %.0f Mi" % (lim[pod][0] / 2**20))
            if pod in cpu:
                parts.append("cpu %.2f cores" % cpu[pod][0])
            lines.append(f"  pod {pod}: " + ", ".join(parts))
    ev = json.loads(kubectl("-n", NS, "get", "events", "-o", "json"))["items"]
    recent = []
    for e in ev:
        if e.get("involvedObject", {}).get("kind") not in ("Pod", "ReplicaSet", "Deployment"):
            continue
        if e["involvedObject"].get("name", "").startswith("loadgen"):
            continue
        ts = e.get("lastTimestamp") or e.get("eventTime") or e["metadata"]["creationTimestamp"]
        t = time.mktime(time.strptime(ts[:19], "%Y-%m-%dT%H:%M:%S")) - time.timezone
        if t >= since - 2:
            kind = e["involvedObject"]["kind"]
            recent.append((t, kind == "Deployment", f"{e['type']} {e['reason']} {kind}/"
                           f"{e['involvedObject']['name']}: {e.get('message', '')[:140]}"))
    recent.sort()
    # Deployment-level events (rollouts, scaling) are always shown; pod events are capped at the last 10.
    pod_ev = [x for x in recent if not x[1]][-10:]
    keep = sorted([x for x in recent if x[1]] + pod_ev)
    lines.append("Recent events:")
    lines += ["  " + m for _, _, m in keep] or ["  (none)"]
    return "\n".join(lines)


# ----------------------------------------------------------------------------- model calls
DETECT = ("Decide whether there is an anomaly right now and, if so, which service is affected "
          "(backend or frontend). Describe the symptom briefly and rate severity as low, medium or high.")
DIAGNOSE = ("Name the most probable root cause. Choose one or more of: \"bad_rollout\" (a recent "
            "deployment change makes containers crash or fail to start), \"memory_limit\" (containers are "
            "killed because their memory limit is too low), \"network_delay\" (slow network between "
            "services while CPU and memory look normal), \"none\". Give short evidence and a confidence "
            "between 0 and 1.")
ACT = ("Choose ONE action from the allowed list that fixes the root cause, or \"none\" if no allowed "
       "action can fix it. Allowed actions: rollback_deployment(name) rolls a deployment back to its "
       "previous revision; restart_deployment(name) restarts all its pods; scale_deployment(name, "
       "replicas); set_memory_limit(name, value) with value such as \"256Mi\"; delete_pod(name) deletes one "
       "pod; none. Deployment names are backend and frontend. Give a short reason.")
SYSTEM = ("You are an on-call site reliability engineer for a small web shop running on Kubernetes. "
          "The frontend serves users and calls the backend. Reply with JSON only.")


def llm(prompt, seed, log):
    body = {"model": MODEL, "system": SYSTEM, "prompt": prompt, "format": "json", "stream": False,
            "keep_alive": "60m",
            "options": {"temperature": TEMPERATURE, "seed": seed, "num_predict": NUM_PREDICT}}
    t = time.time()
    req = urllib.request.Request(OLLAMA + "/api/generate", data=json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=300) as r:
        d = json.load(r)
    dt = time.time() - t
    try:
        out = json.loads(d["response"])
        if not isinstance(out, dict):
            raise ValueError("not an object")
        ok = True
    except Exception:
        out, ok = {}, False
    log.append({"t": t, "dt": dt, "prompt_tokens": d.get("prompt_eval_count", 0),
                "output_tokens": d.get("eval_count", 0), "raw": d["response"], "parsed": ok})
    return out


def as_list(x):
    if x is None:
        return []
    if isinstance(x, str):
        return [x]
    if isinstance(x, list):
        return [str(i) for i in x]
    return [str(x)]


def truthy(x):
    return x is True or (isinstance(x, str) and x.strip().lower() in ("true", "yes"))


def decide_single(obs, seed, log):
    prompt = (f"Current observations:\n{obs}\n\nDo the following:\n1. {DETECT}\n2. {DIAGNOSE}\n3. {ACT}\n\n"
              'Reply as JSON: {"anomaly": true/false, "service": "...", "symptom": "...", "severity": "...", '
              '"cause": ["..."], "evidence": "...", "confidence": 0.0, "action": "...", '
              '"args": {...}, "reason": "..."}')
    out = llm(prompt, seed, log)
    t = time.time()
    return {"anomaly": truthy(out.get("anomaly")), "service": str(out.get("service", "")),
            "cause": as_list(out.get("cause")), "action": str(out.get("action", "none")),
            "args": out.get("args") if isinstance(out.get("args"), dict) else {},
            "t_flag": t, "t_cause": t, "t_action": t, "raw": out}


def decide_multi(obs, seed, log, stop):
    d = llm(f"Current observations:\n{obs}\n\n{DETECT}\n\n"
            'Reply as JSON: {"anomaly": true/false, "service": "...", "symptom": "...", "severity": "..."}',
            seed, log)
    res = {"anomaly": truthy(d.get("anomaly")), "service": str(d.get("service", "")), "cause": [],
           "action": "none", "args": {}, "t_flag": time.time(), "t_cause": None, "t_action": None,
           "raw": {"detector": d}}
    if not res["anomaly"] or stop.is_set():
        return res
    g = llm(f"Current observations:\n{obs}\n\nDetector alert: {json.dumps(d)}\n\n{DIAGNOSE}\n\n"
            'Reply as JSON: {"cause": ["..."], "evidence": "...", "confidence": 0.0}', seed + 1, log)
    res["cause"], res["t_cause"], res["raw"]["diagnoser"] = as_list(g.get("cause")), time.time(), g
    if stop.is_set():
        return res
    a = llm(f"Current observations:\n{obs}\n\nDiagnosis: {json.dumps(g)}\n\n{ACT}\n\n"
            'Reply as JSON: {"action": "...", "args": {...}, "reason": "..."}', seed + 2, log)
    res["action"] = str(a.get("action", "none"))
    res["args"] = a.get("args") if isinstance(a.get("args"), dict) else {}
    res["t_action"], res["raw"]["actor"] = time.time(), a
    return res


# ----------------------------------------------------------------------------- actions
def parse_action(action, args):
    """Normalise model output to (verb, name, value). Accepts 'verb(name, value)' or verb + args."""
    s = action.strip()
    m = re.match(r"^\s*([A-Za-z_]+)\s*(?:\((.*?)\)?)?\s*$", s, re.S)
    verb, inner = (m.group(1), m.group(2) or "") if m else (s, "")
    if not m and " " in s:  # 'rollback_deployment backend'
        verb, inner = s.split(" ", 1)
    pos, kw = [], {}
    for part in [p.strip() for p in inner.split(",") if p.strip()]:
        kv = re.match(r"^([A-Za-z_]+)\s*[=:]\s*(.+)$", part)
        if kv:
            kw[kv.group(1).lower()] = kv.group(2).strip().strip("'\"")
        else:
            pos.append(part.strip("'\""))
    merged = {**kw, **{str(k).lower(): v for k, v in args.items()}}
    pick = lambda keys: next((merged[k] for k in keys if merged.get(k) not in (None, "")), None)
    name = pick(["name", "deployment", "deployment_name", "pod", "pod_name", "service", "target"])
    if name is None and pos:
        name = pos.pop(0)
    value = pick(["value", "replicas", "limit", "memory", "memory_limit", "count"])
    if value is None and pos:
        value = pos[0]
    return verb.lower(), str(name or "").strip().strip("'\""), None if value is None else str(value).strip()


def apply_action(action, args):
    """Apply one whitelisted action. Returns (applied, description)."""
    verb, name, value = parse_action(action, args)
    if verb in ("none", "", "null"):
        return False, "none"
    if verb == "delete_pod":
        if not re.match(r"^(backend|frontend)-[a-z0-9-]+$", name):
            return False, f"rejected: bad pod name {name!r}"
        r = subprocess.run(["kubectl", *CTX, "-n", NS, "delete", "pod", name, "--wait=false"],
                           capture_output=True, text=True)
        return r.returncode == 0, f"delete_pod {name}" + ("" if r.returncode == 0 else " (not found)")
    if name not in ("backend", "frontend"):
        return False, f"rejected: unknown deployment {name!r}"
    if verb == "rollback_deployment":
        r = subprocess.run(["kubectl", *CTX, "-n", NS, "rollout", "undo", f"deploy/{name}"],
                           capture_output=True, text=True)
        return r.returncode == 0, f"rollback {name}" + ("" if r.returncode == 0 else ": " + r.stderr.strip()[:80])
    if verb == "restart_deployment":
        kubectl("-n", NS, "rollout", "restart", f"deploy/{name}")
        return True, f"restart {name}"
    if verb == "scale_deployment":
        try:
            n = int(float(value))
        except (TypeError, ValueError):
            return False, f"rejected: bad replicas {value!r}"
        if not 0 <= n <= 5:
            return False, f"rejected: replicas {n} out of range"
        kubectl("-n", NS, "scale", f"deploy/{name}", f"--replicas={n}")
        return True, f"scale {name} {n}"
    if verb == "set_memory_limit":
        if value is None or not re.match(r"^\d+(Mi|Gi)$", value):
            return False, f"rejected: bad memory value {value!r}"
        mib = int(value[:-2]) * (1024 if value.endswith("Gi") else 1)
        if not 16 <= mib <= 1024:
            return False, f"rejected: memory {value} out of range"
        kubectl("-n", NS, "set", "resources", f"deploy/{name}", f"--limits=memory={value}")
        return True, f"set_memory_limit {name} {value}"
    return False, f"rejected: unknown action {verb!r}"


# ----------------------------------------------------------------------------- faults
CHAOS = """apiVersion: chaos-mesh.org/v1alpha1
kind: NetworkChaos
metadata:
  name: net-delay
  namespace: shop
spec:
  action: delay
  mode: all
  selector:
    namespaces: [shop]
    labelSelectors: {app: frontend}
  delay: {latency: "300ms", jitter: "50ms", correlation: "0"}
  direction: to
  duration: "%ds"
"""


class NetworkFault:
    """Network delay on the frontend's traffic. Re-applied after any agent action, so that restarting
    or deleting pods does not remove it: the fault models a problem in the network path, not in a pod."""

    def __init__(self):
        self.end = None

    def start(self):
        self.end = time.time() + CHAOS_SECONDS
        kubectl("apply", "-f", "-", input_text=CHAOS % CHAOS_SECONDS)

    def reapply(self):
        if self.end is None:
            return
        left = int(self.end - time.time())
        kubectl("-n", NS, "delete", "networkchaos", "net-delay", "--ignore-not-found", "--wait=true")
        if left > 5:
            subprocess.run(["kubectl", *CTX, "-n", NS, "rollout", "status", "deploy/frontend", "--timeout=60s"],
                           capture_output=True)
            kubectl("apply", "-f", "-", input_text=CHAOS % left)


def inject(scenario, net):
    if scenario in ("S1",):
        kubectl("-n", NS, "patch", "deploy", "backend", "--type=json", "-p",
                '[{"op":"replace","path":"/spec/template/spec/containers/0/args","value":["--mode","backnd"]}]')
    if scenario in ("S2", "S4"):
        kubectl("-n", NS, "set", "resources", "deploy/backend", "--limits=memory=48Mi")
    if scenario in ("S3", "S4"):
        net.start()


def reset(baseline_p95=None):
    kubectl("-n", NS, "delete", "networkchaos", "--all", "--ignore-not-found", "--wait=true", check=False)
    kubectl("-n", NS, "delete", "deploy", "backend", "frontend", "--ignore-not-found", "--wait=true")
    kubectl("apply", "-f", APP_YAML)
    kubectl("-n", NS, "rollout", "status", "deploy/backend", "--timeout=180s", timeout=200)
    kubectl("-n", NS, "rollout", "status", "deploy/frontend", "--timeout=180s", timeout=200)
    # Wait until the 20 s metric windows no longer contain anything from the previous run.
    time.sleep(25)
    if baseline_p95 is None:
        return
    streak, t_end = 0, time.time() + 180
    while time.time() < t_end:
        s = health_sample(baseline_p95)
        streak = streak + 1 if s["ok"] else 0
        if streak >= CONSEC:
            return
        time.sleep(POLL)
    raise RuntimeError("cluster did not become healthy after reset")


def measure_baseline():
    reset()
    vals = []
    for _ in range(12):
        v = prom_scalar('histogram_quantile(0.95, sum by (le) '
                        '(rate(http_request_duration_seconds_bucket{service="frontend"}[20s])))')
        if v is not None:
            vals.append(v)
        time.sleep(POLL)
    vals.sort()
    return vals[len(vals) // 2]


# ----------------------------------------------------------------------------- one run
def run_once(scenario, setup, rep, baseline_p95):
    reset(baseline_p95)
    seed = 1000 + 10 * rep
    net = NetworkFault()
    t0 = time.time()
    inject(scenario, net)
    mon = HealthMonitor(baseline_p95, t0)
    mon.start()
    calls, decisions, actions = [], [], []
    stop = mon.confirmed

    def agent_loop():
        cycle = 0
        while not stop.is_set() and time.time() - t0 < TIMEOUT and len(actions) < MAX_ACTIONS:
            t_obs = time.time()
            try:
                obs = observe(baseline_p95, t0)
            except Exception as e:
                obs = f"(observation failed: {e})"
            s = seed + 100 * cycle
            d = decide_single(obs, s, calls) if setup == "single" else decide_multi(obs, s, calls, stop)
            d["t_obs"], d["obs"] = t_obs, obs
            decisions.append(d)
            cycle += 1
            if stop.is_set() or time.time() - t0 >= TIMEOUT:
                break
            if d["anomaly"] and d["action"].strip().lower() not in ("none", "", "null"):
                try:
                    applied, desc = apply_action(d["action"], d["args"])
                except Exception as e:
                    applied, desc = False, f"error: {e}"
                actions.append({"t": time.time(), "action": d["action"], "args": d["args"],
                                "applied": applied, "desc": desc})
                if applied:
                    if scenario in ("S3", "S4"):
                        net.reapply()
                    stop.wait(POST_ACTION_WAIT)
                    continue
            wait = POLL - (time.time() - t_obs)
            if wait > 0:
                stop.wait(wait)

    if setup != "control":
        th = threading.Thread(target=agent_loop, daemon=True)
        th.start()
    while not mon.confirmed.is_set() and time.time() - t0 < TIMEOUT:
        time.sleep(1)
    recovered = mon.confirmed.is_set()
    if recovered:
        time.sleep(WINDOW)
    mon.stop_flag.set()
    if setup != "control":
        th.join(timeout=320)
    mon.join(timeout=30)
    window = [s for s in mon.samples if recovered and s["t"] > mon.t_h]
    stable = recovered and sum(1 for s in window if not s.get("ok")) <= 1
    return {
        "scenario": scenario, "setup": setup, "rep": rep, "seed": seed, "t0": t0,
        "baseline_p95": baseline_p95, "recovered": recovered, "t_rec": (mon.t_h - t0) if recovered else None,
        "stable": stable, "backend_ok_window": recovered and all(s.get("backend_ok") for s in window),
        "decisions": decisions, "actions": actions, "calls": calls, "health": mon.samples,
        "chaos_end": net.end,
    }


# ----------------------------------------------------------------------------- main
def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--reps", type=int, default=20)
    ap.add_argument("--pilot", action="store_true")
    ap.add_argument("--control-reps", type=int, default=None,
                    help="repetitions for the no-agent control (default: same as --reps)")
    ap.add_argument("--out", default=os.path.join(HERE, "..", "results", "runs.jsonl"))
    ap.add_argument("--scenarios", default=",".join(SCENARIOS))
    ap.add_argument("--setups", default=",".join(SETUPS))
    a = ap.parse_args()
    reps = 1 if a.pilot else a.reps
    os.makedirs(os.path.dirname(os.path.abspath(a.out)), exist_ok=True)
    done = set()
    if os.path.exists(a.out):
        for line in open(a.out, encoding="utf-8"):
            r = json.loads(line)
            done.add((r["scenario"], r["setup"], r["rep"]))
    creps = reps if a.control_reps is None else min(a.control_reps, reps)
    plan = [(s, u, r) for r in range(reps) for s in a.scenarios.split(",") for u in a.setups.split(",")
            if u != "control" or r < creps]
    random.Random(42).shuffle(plan)
    plan = [p for p in plan if p not in done]
    print(f"{len(plan)} runs to do ({len(done)} already logged)", flush=True)
    base_file = os.path.join(os.path.dirname(os.path.abspath(a.out)), "baseline.json")
    if os.path.exists(base_file):
        baseline = json.load(open(base_file))["p95"]
    else:
        baseline = measure_baseline()
        json.dump({"p95": baseline, "t": time.time()}, open(base_file, "w"))
    print(f"baseline p95 = {1000 * baseline:.1f} ms", flush=True)
    for i, (s, u, r) in enumerate(plan, 1):
        t = time.time()
        try:
            res = run_once(s, u, r, baseline)
        except Exception as e:
            print(f"[{i}/{len(plan)}] {s} {u} rep{r}: ERROR {e}", flush=True)
            time.sleep(10)
            continue
        with open(a.out, "a", encoding="utf-8") as f:
            f.write(json.dumps(res) + "\n")
        acts = "; ".join(x["desc"] for x in res["actions"]) or "-"
        tr = "timeout" if res["t_rec"] is None else f"{res['t_rec']:.0f}s"
        print(f"[{i}/{len(plan)}] {s} {u} rep{r}: T_rec={tr} stable={res['stable']} "
              f"calls={len(res['calls'])} actions={acts} ({time.time() - t:.0f}s)", flush=True)


if __name__ == "__main__":
    main()
