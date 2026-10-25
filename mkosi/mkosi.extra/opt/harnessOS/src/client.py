"""Client library (M17-2): a Python SDK wrapping the harnessOS API."""
import json
from urllib.request import Request, urlopen


class HarnessOSClient:
    def __init__(self, base_url, token=None):
        self.base_url = base_url.rstrip("/")
        self.token = token

    def _headers(self):
        h = {"Content-Type": "application/json"}
        if self.token:
            h["Authorization"] = f"Bearer {self.token}"
        return h

    def _get(self, path):
        req = Request(self.base_url + path, headers=self._headers())
        with urlopen(req, timeout=30) as resp:
            return json.loads(resp.read())

    def _post(self, path, data):
        req = Request(self.base_url + path,
                      data=json.dumps(data).encode(),
                      headers={**self._headers(),
                               "Content-Type": "application/json"})
        with urlopen(req, timeout=30) as resp:
            return json.loads(resp.read())

    def health(self):
        return self._get("/health")

    def runs(self):
        return self._get("/runs")

    def run_journal(self, run_id):
        return self._get(f"/runs/{run_id}")

    def workflows(self):
        return self._get("/workflows")

    def metrics(self):
        return self._get("/metrics")

    def run_workflow(self, params):
        return self._post("/run", {"params": params})
