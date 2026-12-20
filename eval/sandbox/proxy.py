"""
Model proxy: the only thing a task container can reach.

It holds the API key, so commands the agent runs never see it, and it only
forwards chat completions for one fixed model. It adds up cost and tokens
per attempt and refuses further calls once an attempt reaches its cost cap.

    POST /t/<attempt>/v1/chat/completions   forwarded to the provider
    GET  /t/<attempt>/usage                 totals for that attempt

Free APIs limit requests per minute, and some count failed requests towards a
daily limit, so the proxy spaces requests out and does the few retries itself.
"Too many requests" pauses every attempt, not just the one that hit it. When
the proxy gives up it answers with PROVIDER_UNAVAILABLE, which ends the attempt.

With FAKE_DIR set, replies come from <FAKE_DIR>/<attempt>.json (a list of
assistant messages) instead of a real model. That tests the whole pipeline
without an API key.
"""
import json
import os
import re
import threading
import time
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

UPSTREAM = os.environ.get("UPSTREAM", "")
API_KEY = os.environ.get("MODEL_API_KEY", "")
MODEL = os.environ.get("MODEL", "fake")
CAP = float(os.environ.get("COST_CAP", "0") or 0)
PROVIDERS = [p for p in os.environ.get("PROVIDER_ORDER", "").split(",") if p]
FAKE_DIR = os.environ.get("FAKE_DIR", "")

# Seconds between requests, and waits before each retry.
SPACING = float(os.environ.get("SPACING", "0") or 0)
RETRY_WAITS = (20, 40)
BUSY_WAITS = (5, 10, 20, 30, 60, 120, 120)     # after "too many requests"; it often clears within seconds

usage = {}
lock = threading.Lock()
pace_lock = threading.Lock()
last_request = 0.0
pause_until = 0.0


def totals(attempt):
    return usage.setdefault(attempt, {
        "calls": 0, "errors": 0, "cost": 0.0, "prompt_tokens": 0,
        "completion_tokens": 0, "capped": False, "hosts": [], "last_error": "", "seconds": 0.0, "slowest": 0.0, "busy": 0,
    })


def fake_reply(attempt, n):
    with open(os.path.join(FAKE_DIR, attempt + ".json"), encoding="utf-8") as f:
        messages = json.load(f)
    message = messages[min(n, len(messages) - 1)]
    return 200, {
        "id": "fake", "object": "chat.completion", "created": 0, "model": "fake", "provider": "fake",
        "choices": [{"index": 0, "message": message,
                     "finish_reason": "tool_calls" if message.get("tool_calls") else "stop"}],
        "usage": {"prompt_tokens": 100, "completion_tokens": 10, "total_tokens": 110, "cost": 0.001},
    }


def wait_turn():
    """Keep requests at least SPACING seconds apart, and respect a pause, across all attempts."""
    global last_request
    with pace_lock:
        time.sleep(max(0.0, last_request + SPACING - time.time(), pause_until - time.time()))
        last_request = time.time()


def retryable(status, data):
    """Worth another try: server trouble or a per-minute limit, but not a daily limit."""
    return status >= 500 or (status == 429 and "per-day" not in json.dumps(data))


def call_model(body, on_busy=lambda: None):
    global pause_until
    tries = 0
    while True:
        wait_turn()
        status, data = forward(body)
        # A provider can report a failure inside a 200 reply.
        if status == 200 and not data.get("choices"):
            status = 502
        waits = BUSY_WAITS if status == 429 else RETRY_WAITS
        if status == 200 or tries >= len(waits) or not retryable(status, data):
            return status, data
        if status == 429:
            on_busy()
            pause_until = max(pause_until, time.time() + waits[tries])
        else:
            time.sleep(waits[tries])
        tries += 1


def forward(body):
    body["model"] = MODEL
    if PROVIDERS:
        body["provider"] = {"order": PROVIDERS, "allow_fallbacks": False}
    req = urllib.request.Request(
        UPSTREAM.rstrip("/") + "/chat/completions",
        data=json.dumps(body).encode("utf-8"),
        headers={"Content-Type": "application/json", "Authorization": f"Bearer {API_KEY}"},
    )
    try:
        with urllib.request.urlopen(req, timeout=300) as resp:
            return resp.status, json.loads(resp.read())
    except urllib.error.HTTPError as e:
        raw = e.read().decode("utf-8", "replace")
        try:
            return e.code, json.loads(raw)
        except ValueError:
            return e.code, {"error": {"message": raw[:500]}}
    except Exception as e:
        return 502, {"error": {"message": f"proxy could not reach the model: {type(e).__name__}"}}


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *args):
        pass

    def send(self, status, data):
        raw = json.dumps(data).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("x-should-retry", "false")     # the client library would repeat the retries done here
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self):
        m = re.fullmatch(r"/t/([\w.-]+)/usage", self.path)
        if m:
            with lock:
                return self.send(200, dict(totals(m.group(1))))
        self.send(200 if self.path == "/health" else 404, {})

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))) or b"{}")
        m = re.fullmatch(r"/t/([\w.-]+)/v1/chat/completions", self.path)
        if not m:
            return self.send(404, {"error": {"message": "not allowed"}})
        attempt = m.group(1)
        with lock:
            t = totals(attempt)
            if CAP and t["cost"] >= CAP:
                t["capped"] = True
                return self.send(402, {"error": {"message": "cost cap for this attempt reached"}})
            n = t["calls"]
        start = time.time()
        status, data = fake_reply(attempt, n) if FAKE_DIR else call_model(body, lambda: t.update(busy=t["busy"] + 1))
        waited = time.time() - start
        with lock:
            t["seconds"] += waited
            t["slowest"] = max(t["slowest"], waited)
            if status == 200:
                u = data.get("usage") or {}
                t["calls"] += 1
                t["cost"] += float(u.get("cost") or 0)
                t["prompt_tokens"] += u.get("prompt_tokens") or 0
                t["completion_tokens"] += u.get("completion_tokens") or 0
                if data.get("provider") and data["provider"] not in t["hosts"]:
                    t["hosts"].append(data["provider"])
            else:
                t["errors"] += 1
                t["last_error"] = f"{status}: {json.dumps(data)[:300]}"
        if status == 429 or status >= 500:
            reason = "too many requests" if status == 429 else f"error {status}"
            status, data = 503, {"error": {"message": f"PROVIDER_UNAVAILABLE: {reason}, even after waiting"}}
        self.send(status, data)


if __name__ == "__main__":
    ThreadingHTTPServer(("0.0.0.0", 8080), Handler).serve_forever()
