"""Webhook notifications (M17-1): journal events pushed to subscribers.
Subscribers register with a URL and an event filter. Matching events are
POSTed as JSON."""
import json
import os
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.request import Request, urlopen


class WebhookRegistry:
    def __init__(self, path):
        self.path = path
        self.subscribers = []
        self._load()

    def _load(self):
        if os.path.exists(self.path):
            with open(self.path) as f:
                data = json.load(f)
            self.subscribers = data.get("subscribers", [])
            self.dead_letters = data.get("dead_letters", [])

    def save(self):
        os.makedirs(os.path.dirname(self.path), exist_ok=True)
        with open(self.path, "w") as f:
            json.dump({"subscribers": self.subscribers,
                   "dead_letters": getattr(self, "dead_letters", [])},
                  f, indent=1)

    def register(self, url, event_types=None):
        entry = {"url": url, "event_types": event_types or ["*"]}
        self.subscribers.append(entry)
        self.save()
        return entry

    def notify(self, event_type, payload, max_retries=3,
               backoff_s=0.1):
        """M47: transient failures retry with exponential backoff;
        exhausted deliveries land in the dead-letter list (persisted,
        queryable) — never silently lost."""
        import time
        dead = []
        for sub in self.subscribers:
            types = sub.get("event_types", ["*"])
            if "*" not in types and event_type not in types:
                continue
            delivered = False
            last_error = None
            for attempt in range(max_retries):
                try:
                    req = Request(sub["url"],
                                  data=json.dumps(payload).encode(),
                                  headers={"Content-Type":
                                           "application/json"})
                    urlopen(req, timeout=10)
                    delivered = True
                    break
                except Exception as e:  # noqa: BLE001
                    last_error = str(e)[:120]
                    time.sleep(backoff_s * (2 ** attempt))
            if not delivered:
                dead.append({"event_type": event_type, "url": sub["url"],
                             "payload": payload, "error": last_error,
                             "attempts": max_retries})
        if dead:
            self.dead_letters = getattr(self, "dead_letters", [])
            self.dead_letters.extend(dead)
            self.save()
        return dead


class _WebhookTestServer(BaseHTTPRequestHandler):
    def do_POST(self):
        length = int(self.headers.get("Content-Length", 0))
        body = self.rfile.read(length)
        self.server.received.append(json.loads(body))
        self.send_response(200)
        self.end_headers()

    def log_message(self, *args):
        pass


def start_test_server(port):
    server = ThreadingHTTPServer(("127.0.0.1", port), _WebhookTestServer)
    server.received = []
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server
