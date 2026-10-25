"""Turn memoization (M7-1): identical (model, context) -> identical
response, without calling the provider.

The cache is content-addressed by (model identity, exact context bytes).
Losing it only costs money, never correctness. With `persist`, the cache is
published to the registry so other runs reuse it.
"""

import hashlib
import json
import os

from protocol import canonicalize


class TurnCache:
    def __init__(self, runs_dir: str, model_name: str, registry=None):
        self.path = os.path.join(runs_dir, "turn-cache.json")
        self.model_name = model_name
        self.registry = registry
        self.entries = {}
        self._load()

    def key(self, context: str) -> str:
        digest = hashlib.sha256(canonicalize(
            {"model": self.model_name, "context": context})).hexdigest()
        return f"sha256:{digest}"

    def get(self, key: str):
        return self.entries.get(key)

    def put(self, key: str, response) -> None:
        self.entries[key] = response
        self._save()

    def publish(self, run_id: str) -> None:
        """Persist the cache into the registry for cross-run reuse."""
        if self.registry is not None:
            self.registry.register(
                "turn_cache", f"turn-cache:{self.model_name}",
                {"model_name": self.model_name, "entries": self.entries},
                created_by=run_id)

    def _load(self) -> None:
        if os.path.exists(self.path):
            with open(self.path) as f:
                data = json.load(f)
            if data.get("model_name") == self.model_name:
                self.entries = data.get("entries", {})
        elif self.registry is not None:
            for art in self.registry.all("turn_cache"):
                if art["content"].get("model_name") == self.model_name:
                    self.entries.update(art["content"].get("entries", {}))

    def _save(self) -> None:
        os.makedirs(os.path.dirname(self.path), exist_ok=True)
        with open(self.path, "w") as f:
            json.dump({"model_name": self.model_name,
                       "entries": self.entries}, f, sort_keys=True)
