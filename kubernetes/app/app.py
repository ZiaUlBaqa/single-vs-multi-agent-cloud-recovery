"""Demo application for the closed-loop recovery study.

One image, three modes:
  backend   - serves /work, holds a fixed block of memory, exposes /metrics
  frontend  - serves /api by calling backend /work, exposes request and latency metrics
  loadgen   - sends a steady stream of requests to frontend /api
"""
import argparse
import os
import threading
import time
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

BUCKETS = [0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0]
lock = threading.Lock()
counts = {}  # status code -> count
hist = [0] * (len(BUCKETS) + 1)
hsum = 0.0
hcount = 0


def observe(code, dt):
    global hsum, hcount
    with lock:
        counts[code] = counts.get(code, 0) + 1
        for i, b in enumerate(BUCKETS):
            if dt <= b:
                hist[i] += 1
        hist[-1] += 1
        hsum += dt
        hcount += 1


def metrics_text(service):
    out = []
    with lock:
        out.append("# TYPE http_requests_total counter")
        for code, n in sorted(counts.items()):
            out.append(f'http_requests_total{{service="{service}",code="{code}"}} {n}')
        out.append("# TYPE http_request_duration_seconds histogram")
        for i, b in enumerate(BUCKETS):
            out.append(f'http_request_duration_seconds_bucket{{service="{service}",le="{b}"}} {hist[i]}')
        out.append(f'http_request_duration_seconds_bucket{{service="{service}",le="+Inf"}} {hist[-1]}')
        out.append(f'http_request_duration_seconds_sum{{service="{service}"}} {hsum}')
        out.append(f'http_request_duration_seconds_count{{service="{service}"}} {hcount}')
    return "\n".join(out) + "\n"


def make_handler(mode, backend_url):
    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def send(self, code, body, ctype="text/plain"):
            data = body.encode()
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):
            if self.path == "/healthz":
                return self.send(200, "ok")
            if self.path == "/metrics":
                return self.send(200, metrics_text(mode))
            t0 = time.time()
            if mode == "backend" and self.path == "/work":
                time.sleep(0.002)
                code = 200
                self.send(200, "done")
            elif mode == "frontend" and self.path == "/api":
                try:
                    with urllib.request.urlopen(backend_url, timeout=2) as r:
                        r.read()
                    code = 200
                    self.send(200, "ok")
                except Exception:
                    code = 502
                    self.send(502, "backend error")
            else:
                return self.send(404, "not found")
            observe(code, time.time() - t0)

    return H


def loadgen(url, rps):
    def one():
        try:
            with urllib.request.urlopen(url, timeout=3) as r:
                r.read()
        except Exception:
            pass

    while True:
        threading.Thread(target=one, daemon=True).start()
        time.sleep(1.0 / rps)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--mode", required=True, choices=["backend", "frontend", "loadgen"])
    a = ap.parse_args()
    if a.mode == "loadgen":
        loadgen(os.environ.get("TARGET", "http://frontend:8080/api"), float(os.environ.get("RPS", "10")))
        return
    if a.mode == "backend":
        # Working set the memory limit must accommodate (S2 sets a limit below it).
        mb = int(os.environ.get("WORKING_SET_MB", "60"))
        global ballast
        ballast = bytearray(mb * 1024 * 1024)
        for i in range(0, len(ballast), 4096):
            ballast[i] = 1
    backend_url = os.environ.get("BACKEND_URL", "http://backend:8080/work")
    ThreadingHTTPServer(("0.0.0.0", 8080), make_handler(a.mode, backend_url)).serve_forever()


if __name__ == "__main__":
    main()
