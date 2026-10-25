"""Serving endpoints: the full API surface over HTTP (M6-3 + M17-0).

Every request becomes a governed run with the same monitor, journal, and
capabilities. Grants come from operator config; request bodies cannot
elevate. Localhost-only in this milestone.
"""

import json
import os
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from scheduler import RunManager

MAX_BODY = 64 * 1024


def serve(manifest_name, runs_dir, port, grants=None, auth_token=None):
    """Serve a registered workflow. Blocking; returns the server (for tests:
    run in a thread and call shutdown()).

    Grant postures: `grants=None` means the endpoint runs with the
    manifest's declared capabilities (operator trust — the localhost dev
    posture). `grants={}` delegates NOTHING: the run may only do steps
    that need no capabilities. `grants={...}` delegates exactly the named
    capabilities, and `run_workflow` intersects them with the manifest's
    declaration, so the run can never exceed the caller's grants."""
    manager = RunManager(runs_dir, max_workers=2)
    lock = threading.Lock()
    token = auth_token
    registered_grants = grants  # None vs {} are distinct postures

    class _Handler(BaseHTTPRequestHandler):
        def _json(self, payload, status=200):
            body = json.dumps(payload).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            if self.path == "/health":
                return self._json({"status": "ok",
                                   "manifest": manifest_name,
                                   "grants": sorted(
                                       (registered_grants or {}).keys())})
            if self.path == "/runs":
                runs = {}
                sysj = os.path.join(manager.runs_dir,
                                    "system.journal.jsonl")
                if os.path.exists(sysj):
                    with open(sysj) as f:
                        for line in f:
                            if not line.strip():
                                continue
                            rec = json.loads(line)
                            p = rec.get("payload", {})
                            if rec["type"] == "sched.completed":
                                runs[p["run_id"]] = p
                return self._json(runs)
            if self.path.startswith("/runs/"):
                run_id = self.path.split("/runs/")[1].split("/")[0]
                journal = os.path.join(manager.runs_dir, run_id,
                                       "journal.jsonl")
                if os.path.isfile(journal):
                    with open(journal) as f:
                        recs = [json.loads(l) for l in f if l.strip()]
                    return self._json(recs)
                return self._json({"error": "not found"}, 404)
            if self.path == "/metrics":
                from metrics import export_metrics
                return self._json({"metrics": export_metrics(
                    manager.runs_dir)})
            if self.path == "/workflows":
                workflows = manager.registry.all("workflow")
                return self._json({"workflows": [
                    {"name": w["name"], "version":
                     w["content"].get("version", "?")}
                    for w in workflows]})
            return self._json({"error": "not found"}, 404)

        def do_POST(self):
            if token and self.headers.get("Authorization", "") != \
                    f"Bearer {token}":
                return self._json({"error": "unauthorized"}, 401)
            if self.path == "/run":
                return self._do_run()
            return self._json({"error": "not found"}, 404)

        def _do_run(self):
            length = int(self.headers.get("Content-Length", 0))
            if length > MAX_BODY:
                return self._json({"error": "body too large"}, 413)
            raw = self.rfile.read(length)
            try:
                params = (json.loads(raw) if raw else {}).get("params", {})
            except json.JSONDecodeError:
                return self._json({"error": "invalid JSON"}, 400)
            try:
                with lock:
                    run_id = manager.run_workflow(
                        manifest_name, params, parent_run_id="endpoint",
                        caller_capabilities=(dict(registered_grants)
                                             if registered_grants
                                             is not None else None))
                    outcomes = manager.run_all()
                outcome = outcomes.get(run_id, "unknown")
                self._json({"run_id": run_id, "outcome": outcome})
            except ValueError as e:
                self._json({"error": str(e)}, 400)
            except Exception as e:  # noqa: BLE001
                self._json({"error": f"run failed: {e}"}, 500)

        def log_message(self, *args):
            pass

    httpd = ThreadingHTTPServer(("127.0.0.1", port), _Handler)
    httpd.manifest_name = manifest_name
    httpd.runs_dir = runs_dir
    httpd.grants = registered_grants
    return httpd


# --- M33: the listening OS ------------------------------------------------

API_VERSION = "v1"
from protocol import API_REJECTED as RATE_REJECTED  # journaled rejections


def sign_webhook(body: bytes, timestamp: str, secret: str) -> str:
    """M33-3: HMAC-SHA256 over (timestamp, body) — the receiver checks
    both the signature and the timestamp's freshness (replay guard)."""
    import hashlib
    import hmac
    mac = hmac.new(secret.encode("utf-8"),
                   timestamp.encode("utf-8") + b"." + body,
                   hashlib.sha256).hexdigest()
    return f"sha256={mac}"


def verify_webhook(body: bytes, timestamp: str, signature: str,
                   secret: str, tolerance_s: int = 300) -> dict:
    """Verify signature + freshness. Returns {"ok": bool, "reason": str}."""
    import hmac
    from datetime import datetime, timezone
    try:
        age = (datetime.now(timezone.utc)
               - datetime.fromtimestamp(float(timestamp),
                                        tz=timezone.utc)).total_seconds()
    except (ValueError, OverflowError):
        return {"ok": False, "reason": "unparseable timestamp"}
    if abs(age) > tolerance_s:
        return {"ok": False, "reason": f"timestamp outside the "
                                       f"{tolerance_s}s replay window"}
    expected = sign_webhook(body, timestamp, secret)
    if not hmac.compare_digest(expected, signature or ""):
        return {"ok": False, "reason": "signature mismatch"}
    return {"ok": True, "reason": "verified"}


class _RateLimiter:
    """Per-token fixed-window limiter. Counts live in memory; rejections
    are journaled by the caller."""

    def __init__(self, limits=None):
        # limits: {token: {"requests": N, "window_s": S}}
        self.limits = limits or {}
        self._windows = {}

    def allow(self, token):
        rule = self.limits.get(token)
        if not rule:
            return True, None
        import time
        now = time.time()
        window = self._windows.setdefault(token, {"start": now, "count": 0})
        if now - window["start"] >= rule["window_s"]:
            window = self._windows[token] = {"start": now, "count": 0}
        window["count"] += 1
        if window["count"] > rule["requests"]:
            retry_after = int(rule["window_s"] - (now - window["start"])) + 1
            return False, retry_after
        return True, None


def serve_many(runs_dir, port, auth_token=None, grants=None,
               rate_limits=None, tls_cert=None, tls_key=None,
               webhook_secret=None):
    """M33-0: one listener, every registered workflow. POST /v1/run/<name>
    (or /run/<name>) routes to the named workflow; GET /v1/workflows
    lists them; the API version rides every response. M33-1: per-token
    rate limits -> 429 + Retry-After, rejections journaled. M33-2: TLS
    when cert+key are given. M33-3: POST /v1/webhook/<trigger> verifies
    HMAC signatures with replay protection before firing."""
    import ssl
    import threading
    from urllib.parse import urlparse
    from scheduler import RunManager
    manager = RunManager(runs_dir, max_workers=2)
    manager.sysj.open()
    limiter = _RateLimiter(rate_limits)
    lock = threading.Lock()
    # M33-1: a fleet of tokens may share one listener — auth_token is a
    # string or a set of valid bearer tokens
    allowed_tokens = ({auth_token} if isinstance(auth_token, str)
                      else set(auth_token or ()))

    class _ManyHandler(BaseHTTPRequestHandler):
        def _json(self, payload, status=200, extra_headers=None):
            body = json.dumps(payload).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("X-harnessOS-API-Version", API_VERSION)
            for key, value in (extra_headers or {}).items():
                self.send_header(key, str(value))
            self.end_headers()
            self.wfile.write(body)

        def _authorized(self):
            if not allowed_tokens:
                return True
            header = self.headers.get("Authorization", "")
            return header.startswith("Bearer ") and \
                header[len("Bearer "):] in allowed_tokens

        def do_GET(self):
            path = urlparse(self.path).path
            if path in ("/health", f"/{API_VERSION}/health"):
                workflows = [w["name"] for w in
                             manager.registry.all("workflow")]
                return self._json({"status": "ok", "api": API_VERSION,
                                   "workflows": workflows})
            if path in ("/workflows", f"/{API_VERSION}/workflows"):
                workflows = [{"name": w["name"],
                              "version": w["content"].get("version", "?")}
                             for w in manager.registry.all("workflow")]
                return self._json({"api": API_VERSION,
                                   "workflows": workflows})
            return self._json({"error": "not found"}, 404)

        def do_POST(self):
            path = urlparse(self.path).path
            if path.startswith(f"/{API_VERSION}/"):
                path = path[len(f"/{API_VERSION}/"):]
            else:
                path = path[1:]
            # M33-3: a webhook's HMAC signature IS its authentication —
            # the bearer gate does not apply to it
            if path.startswith("webhook/"):
                return self._do_webhook(path[len("webhook/"):])
            if not self._authorized():
                return self._json({"error": "unauthorized"}, 401)
            if path.startswith("run/"):
                return self._do_run(path[len("run/"):])
            return self._json({"error": "not found"}, 404)

        def _rate_gate(self, scope):
            header = self.headers.get("Authorization", "")
            token = header[len("Bearer "):] \
                if header.startswith("Bearer ") else "anonymous"
            key = f"{scope}:{token}"
            ok, retry_after = limiter.allow(key)
            if ok:
                return True
            with lock:
                manager.sysj.reload()
                manager.sysj.append(RATE_REJECTED, {
                    "scope": scope, "token": token[:8],
                    "retry_after": retry_after})
            self._json({"error": "rate limit exceeded"},
                       429, {"Retry-After": retry_after})
            return False

        def _do_run(self, name):
            if not self._rate_gate(f"run:{name}"):
                return
            length = int(self.headers.get("Content-Length", 0))
            if length > MAX_BODY:
                return self._json({"error": "body too large"}, 413)
            raw = self.rfile.read(length)
            try:
                params = (json.loads(raw) if raw else {}).get("params", {})
            except json.JSONDecodeError:
                return self._json({"error": "invalid JSON"}, 400)
            try:
                with lock:
                    run_id = manager.run_workflow(
                        name, params, parent_run_id="endpoint",
                        caller_capabilities=(dict(grants)
                                             if grants is not None
                                             else None))
                    outcomes = manager.run_all()
                self._json({"run_id": run_id,
                            "outcome": outcomes.get(run_id, "unknown")})
            except ValueError as e:
                self._json({"error": str(e)}, 400)
            except Exception as e:  # noqa: BLE001
                self._json({"error": f"run failed: {e}"}, 500)

        def _do_webhook(self, trigger_id):
            if not webhook_secret:
                return self._json({"error": "webhooks not configured"},
                                  404)
            if not self._rate_gate(f"webhook:{trigger_id}"):
                return
            length = int(self.headers.get("Content-Length", 0))
            body = self.rfile.read(length)
            timestamp = self.headers.get("X-harnessOS-Timestamp", "")
            signature = self.headers.get("X-harnessOS-Signature", "")
            verdict = verify_webhook(body, timestamp, signature,
                                     webhook_secret)
            if not verdict["ok"]:
                with lock:
                    manager.sysj.reload()
                    manager.sysj.append(RATE_REJECTED, {
                        "scope": f"webhook:{trigger_id}",
                        "reason": verdict["reason"]})
                return self._json({"error": "webhook rejected",
                                   "reason": verdict["reason"]}, 401)
            try:
                payload = json.loads(body) if body else {}
            except json.JSONDecodeError:
                return self._json({"error": "invalid JSON"}, 400)
            from triggers import TriggerRegistry
            registry = TriggerRegistry(manager.runs_dir, manager)
            result = registry.webhook(trigger_id, params=payload)
            if result is None:
                return self._json({"error": "unknown trigger"}, 404)
            manager.run_all()
            return self._json({"accepted": True, "fired": result})

        def log_message(self, *args):
            pass

    httpd = ThreadingHTTPServer(("127.0.0.1", port), _ManyHandler)
    if tls_cert and tls_key:
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.load_cert_chain(tls_cert, tls_key)
        httpd.socket = context.wrap_socket(httpd.socket,
                                           server_side=True)
    httpd.api_version = API_VERSION
    return httpd


def generate_dev_cert(directory, common_name="harnessos-dev"):
    """M33-2: a self-signed development certificate via the openssl CLI
    (the stdlib cannot mint certificates). Returns (cert, key) paths."""
    import subprocess
    cert = os.path.join(directory, "dev-cert.pem")
    key = os.path.join(directory, "dev-key.pem")
    subprocess.run(
        ["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes",
         "-keyout", key, "-out", cert, "-days", "30",
         "-subj", f"/CN={common_name}"],
        capture_output=True, text=True, timeout=120, check=True)
    return cert, key
