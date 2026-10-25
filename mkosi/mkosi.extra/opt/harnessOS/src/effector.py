"""The effector: executes ADMITTED intents. Frozen contract: SPEC.md.

Admission is the caller's job — the agent loop journals the admission before
calling execute(). The effector never reads capabilities and never decides;
`read_roots` is configuration wired by the caller (which absolute paths it may
touch), not policy evaluation. SPEC v3 adds two more wired-as-configuration
enforcement points in the same spirit: `egress` (the compiled allow_domains
ACL checked before any fetch leaves the node) and `device_bus` (the SimBus,
or a real driver, behind the device.command/device.read contract).
"""

import json
import os
import subprocess
import urllib.request

from protocol import INLINE_LIMIT, PREVIEW_CHARS

MAX_FETCH_BODY = 1024 * 1024


class Effector:
    def __init__(self, workspace: str, read_roots=None, run_manager=None,
                 egress=None, device_bus=None, update_state=None):
        self.workspace = os.path.abspath(workspace)
        self.read_roots = [os.path.abspath(r) for r in (read_roots or [])]
        self.run_manager = run_manager
        self.egress = egress            # compiled ACL (dict) or None
        self.device_bus = device_bus    # SimBus or real driver, or None
        self.update_state = update_state  # A/B slot state path, or None
        os.makedirs(self.workspace, exist_ok=True)
        os.makedirs(os.path.join(self.workspace, "artifacts"), exist_ok=True)

    def execute(self, intent: dict, intent_id: str, run_id=None) -> dict:
        kind = intent.get("kind")
        if kind == "write_file":
            return self._write_file(intent)
        if kind == "read_file":
            return self._read_file(intent, intent_id)
        if kind == "list_dir":
            return self._list_dir(intent)
        if kind == "run_command":
            return self._run_command(intent, intent_id)
        if kind == "fetch_url":
            return self._fetch_url(intent, intent_id)
        if kind == "device.command":
            return self._device_command(intent)
        if kind == "device.read":
            return self._device_read(intent)
        if kind == "update.apply":
            return self._update_apply(intent)
        if kind == "spawn_run":
            return self._spawn_run(intent, intent_id, run_id)
        if kind == "train.start":
            return self._train_start(intent, intent_id, run_id)
        if kind == "train.finetune":
            return self._train_finetune(intent, intent_id, run_id)
        if kind == "eval.run":
            return self._eval_run(intent, run_id)
        if kind == "model.infer":
            return self._model_infer(intent)
        if kind == "model.route":
            return self._model_route(intent)
        if kind == "memory.recall":
            return self._memory_recall(intent)
        if kind == "agent.negotiate":
            return self._agent_negotiate(intent)
        if kind == "agent.message":
            return {"kind": "agent_message",
                    "target_agent": intent["target_agent"],
                    "message": intent["message"]}
        if kind == "run.fork":
            return self._fork(intent)
        if kind == "package.install":
            return self._package_install(intent, run_id)
        if kind == "model.merge":
            return self._model_merge(intent, run_id)
        raise ValueError(f"effector cannot execute intent kind: {kind!r}")

    def _device_command(self, intent: dict) -> dict:
        if self.device_bus is None:
            return {"kind": "device_command",
                    "device": intent.get("device"),
                    "error": "no device bus attached"}
        return self.device_bus.command(intent.get("device"),
                                       intent.get("command"),
                                       intent.get("args") or {})

    def _device_read(self, intent: dict) -> dict:
        if self.device_bus is None:
            return {"kind": "device_read",
                    "device": intent.get("device"),
                    "error": "no device bus attached"}
        return self.device_bus.read(intent.get("device"),
                                    intent.get("reading"))

    def _update_apply(self, intent: dict) -> dict:
        if self.update_state is None:
            return {"kind": "update_apply",
                    "error": "no update state attached"}
        import selfupdate
        return selfupdate.apply_update(self.update_state,
                                       intent.get("manifest"))

    def _package_install(self, intent: dict, run_id) -> dict:
        if self.run_manager is None:
            return {"kind": "package_install",
                    "error": "no run manager attached"}
        try:
            result = self.run_manager.registry.install_package(
                intent["package"], installer_run_id=run_id or "unknown")
        except ValueError as e:
            return {"kind": "package_install", "error": str(e)}
        return {"kind": "package_install", "skill_id": result["skill_id"],
                "deduped": result["deduped"]}

    def _fork(self, intent: dict) -> dict:
        """Time travel: derive a new run from a prefix of an old one. The
        parent journal is never touched."""
        if self.run_manager is None:
            return {"kind": "fork", "error": "no run manager attached"}
        try:
            child_run_id = self.run_manager.fork(
                intent["source_run_id"], intent["from_seq"])
        except ValueError as e:
            return {"kind": "fork", "error": str(e)}
        return {"kind": "fork", "child_run_id": child_run_id}

    def _memory_recall(self, intent: dict) -> dict:
        """Gated recall over the derived memory index (M4-1)."""
        if self.run_manager is None:
            return {"kind": "memory_recall", "error": "no run manager attached"}
        from memory import MemoryIndex
        index = MemoryIndex(self.run_manager.runs_dir).rebuild()
        hits = index.search(intent["query"], int(intent.get("k", 3)))
        return {"kind": "memory_recall", "query": intent["query"],
                "hits": hits}

    def _model_route(self, intent: dict) -> dict:
        """Composition by routing: first matching rule wins, default falls
        through. Fail-closed: a model that lost verification mid-flight is
        refused at runtime, not just at publish time."""
        registry = self.run_manager.registry
        router = registry.by_name(intent["router_name"])
        if router is None or router["kind"] != "router":
            return {"kind": "model_route",
                    "error": f"unknown router {intent['router_name']!r}"}
        x = float(intent["x"][0] if isinstance(intent["x"], list)
                  else intent["x"])
        target = None
        for rule in router["content"].get("rules", []):
            if x <= float(rule["if_x_max"]):
                target = rule["model_name"]
                break
        if target is None:
            target = router["content"].get("default")
        if target is None:
            return {"kind": "model_route",
                    "error": f"no rule matched x={x} and no default"}
        if registry.gate_status(target) != "verified":
            return {"kind": "model_route",
                    "error": f"model {target!r} quarantined"}
        resolved = self._resolve_weights(target)
        if resolved is None:
            return {"kind": "model_route",
                    "error": f"unknown model {target!r}"}
        weights, art = resolved
        y = weights["w"] * x + weights["b"]
        return {"kind": "model_route", "router_name": intent["router_name"],
                "routed_to": target, "x": x, "y": y,
                "artifact_id": art["artifact_id"]}

    def _train_finetune(self, intent: dict, intent_id: str, run_id) -> dict:
        """Incremental training: start from the parent's weights, publish an
        adapter lineage-linked to it. The parent is never mutated."""
        if self.run_manager is None:
            return {"kind": "train_finetune",
                    "error": "no run manager attached"}
        parent = self.run_manager.registry.by_name(intent["parent_name"])
        if parent is None or parent["kind"] not in ("model", "adapter"):
            return {"kind": "train_finetune",
                    "error": f"unknown parent {intent['parent_name']!r}"}
        dataset = self.run_manager.registry.by_name(intent["dataset_name"])
        if dataset is None:
            return {"kind": "train_finetune",
                    "error": f"unknown dataset {intent['dataset_name']!r}"}
        train_run_id = self.run_manager.submit_train(
            parent_run_id=run_id or "unknown",
            intent_id=intent_id,
            train_spec={"input_dim": 1, "layers": [{"kind": "linear",
                                                    "units": 1}], "seed": 7},
            model_name=intent["adapter_name"],
            dataset_name=intent["dataset_name"],
            dataset_rows=dataset["content"]["rows"],
            epochs=int(intent.get("epochs", 50)),
            lr=float(intent.get("lr", 0.05)),
            checkpoint_every=int(intent.get("checkpoint_every", 10)),
            suite_name=intent.get("suite_name"),
            adapter_name=intent["adapter_name"],
            parent_id=parent["artifact_id"],
            init_weights=dict(parent["content"]["weights"]))
        return {"kind": "train_finetune", "train_run_id": train_run_id}

    def _resolve_weights(self, name: str):
        """Model or adapter -> effective weights (adapters carry their own)."""
        art = self.run_manager.registry.by_name(name)
        if art is None or art["kind"] not in ("model", "adapter"):
            return None
        return art["content"]["weights"], art

    def _eval_run(self, intent: dict, run_id) -> dict:
        registry = self.run_manager.registry
        model = registry.by_name(intent["model_name"])
        suite = registry.by_name(intent["suite_name"])
        if model is None or model["kind"] not in ("model", "adapter"):
            return {"kind": "eval_run",
                    "error": f"unknown model {intent['model_name']!r}"}
        if suite is None or suite["kind"] != "eval_suite":
            return {"kind": "eval_run",
                    "error": f"unknown suite {intent['suite_name']!r}"}
        weights = model["content"]["weights"]
        results = []
        for check in suite["content"]["checks"]:
            ds = registry.by_name(check["dataset_name"])
            rows = ds["content"]["rows"] if ds else []
            max_err = max(
                (abs(weights["w"] * float(row["x"][0]) + weights["b"]
                     - float(row["y"])) for row in rows),
                default=0.0)
            results.append({
                "dataset_name": check["dataset_name"],
                "max_error": max_err,
                "threshold": check["max_error"],
                "passed": max_err <= check["max_error"]})
        import hashlib as _hl
        from protocol import canonicalize as _canon
        # O6: pin the eval to the exact datasets it measured, so a dataset
        # silently changing after publication is detectable
        dataset_sha256s = {}
        for check in suite["content"]["checks"]:
            ds = registry.by_name(check["dataset_name"])
            if ds is not None:
                dataset_sha256s[check["dataset_name"]] = "sha256:" + _hl.sha256(
                    _canon(ds["content"])).hexdigest()
        report = {"model_id": model["artifact_id"],
                  "suite_name": intent["suite_name"],
                  "results": results,
                  "dataset_sha256s": dataset_sha256s,
                  "passed": all(r["passed"] for r in results)}
        report["content_sha256"] = "sha256:" + _hl.sha256(
            json.dumps(report, sort_keys=True).encode("utf-8")).hexdigest()
        suite_art = registry.by_name(intent["suite_name"])
        registered = registry.register(
            "eval_report",
            f"{intent['model_name']}.{intent['suite_name']}.report",
            report, created_by=run_id or "unknown",
            parents=[model["artifact_id"], suite_art["artifact_id"]]
            if suite_art else [model["artifact_id"]])
        # M9-2 unification: the gate verdict is itself a verified/rejected
        # fact in the ledger, so gate_status reads facts like every other
        # verified claim
        registry.register(
            "fact", f"fact:model-gate:{intent['model_name']}:"
                    f"{intent['suite_name']}",
            {"claim_kind": "model-gate", "model_id": model["artifact_id"],
             "model_name": intent["model_name"],
             "suite_name": intent["suite_name"],
             "dataset_sha256s": dataset_sha256s,
             "passed": report["passed"]},
            created_by=run_id or "unknown",
            parents=[model["artifact_id"]])
        return {"kind": "eval_run", "model_name": intent["model_name"],
                "passed": report["passed"],
                "report_id": registered["artifact_id"]}

    def _model_infer(self, intent: dict) -> dict:
        resolved = self._resolve_weights(intent["model_name"])
        if resolved is None:
            return {"kind": "model_infer",
                    "error": f"unknown model {intent['model_name']!r}"}
        weights, art = resolved
        x = float(intent["x"][0] if isinstance(intent["x"], list)
                  else intent["x"])
        y = weights["w"] * x + weights["b"]
        return {"kind": "model_infer", "model_name": intent["model_name"],
                "x": x, "y": y, "artifact_id": art["artifact_id"]}

    def _train_start(self, intent: dict, intent_id: str, run_id) -> dict:
        """Admitted training: submit a governed, resumable TrainJob."""
        if self.run_manager is None:
            return {"kind": "train_start", "error": "no run manager attached"}
        dataset = self.run_manager.registry.by_name(intent["dataset_name"])
        if dataset is None:
            return {"kind": "train_start",
                    "error": f"unknown dataset {intent['dataset_name']!r}"}
        train_run_id = self.run_manager.submit_train(
            parent_run_id=run_id or "unknown",
            intent_id=intent_id,
            train_spec=intent["spec"],
            model_name=intent["model_name"],
            dataset_name=intent["dataset_name"],
            dataset_rows=dataset["content"]["rows"],
            epochs=int(intent.get("epochs", 50)),
            lr=float(intent.get("lr", 0.05)),
            checkpoint_every=int(intent.get("checkpoint_every", 10)),
            suite_name=intent.get("suite_name"))
        return {"kind": "train_start", "train_run_id": train_run_id}

    def _agent_negotiate(self, intent: dict) -> dict:
        """Journal the negotiation in the target agent's system journal."""
        # For now, negotiation is journaled in the system journal and
        # resolved by the caller (the proposing agent's own journal)
        return {"kind": "agent_negotiate",
                "target_agent": intent["target_agent"],
                "task_description": intent.get("task_description", ""),
                "accepted": True}

    def _spawn_run(self, intent: dict, intent_id: str, run_id) -> dict:
        """Admitted fan-out: submit the child to the attached RunManager.
        Children never spawn (allow_spawn is stripped; depth level 1)."""
        if self.run_manager is None:
            return {"kind": "spawn_run", "error": "no run manager attached"}
        try:
            child_run_id = self.run_manager.submit_child(
                parent_run_id=run_id or "unknown",
                intent_id=intent_id,
                child_goal=intent["child_goal"],
                child_steps=intent.get("child_steps"),
                child_capabilities=intent.get("child_capabilities") or {},
                max_total_tokens=intent.get("child_max_total_tokens"))
        except Exception as e:  # noqa: BLE001 — errors become receipts
            return {"kind": "spawn_run", "error": str(e)}
        return {"kind": "spawn_run", "child_run_id": child_run_id}

    def _resolve_readable(self, path: str):
        """Absolute path inside the workspace, else under a configured read root."""
        if path.startswith("/"):
            full = os.path.abspath(path)
        else:
            full = os.path.abspath(os.path.join(self.workspace, path))
        if full.startswith(self.workspace + os.sep):
            return full
        for root in self.read_roots:
            if full == root or full.startswith(root + os.sep):
                return full
        return None

    def _write_file(self, intent: dict) -> dict:
        full = os.path.abspath(os.path.join(self.workspace, intent["path"]))
        if not full.startswith(self.workspace + os.sep):
            return {"kind": "write_file", "path": intent["path"],
                    "error": "path escapes workspace"}
        data = intent.get("content", "").encode("utf-8")
        os.makedirs(os.path.dirname(full), exist_ok=True)
        with open(full, "wb") as f:
            f.write(data)
        return {"kind": "write_file", "path": intent["path"],
                "bytes_written": len(data)}

    def _read_file(self, intent: dict, intent_id: str) -> dict:
        path = intent["path"]
        full = self._resolve_readable(path)
        if full is None:
            return {"kind": "read_file", "path": path,
                    "error": "path outside workspace and read roots"}
        if not os.path.isfile(full):
            return {"kind": "read_file", "path": path, "error": "not a file"}
        offset = int(intent.get("offset") or 0)
        length = intent.get("length")
        with open(full, "rb") as f:
            f.seek(offset)
            data = f.read(int(length)) if length else f.read()
        receipt = {"kind": "read_file", "path": path, "offset": offset,
                   "bytes_read": len(data)}
        receipt.update(self._body_payload(intent_id, "content", data))
        return receipt

    def _list_dir(self, intent: dict) -> dict:
        rel = intent.get("path") or ""
        full = self._resolve_readable(rel) if rel else self.workspace
        if full is None:
            return {"kind": "list_dir", "path": rel,
                    "error": "path outside workspace and read roots"}
        if not os.path.isdir(full):
            return {"kind": "list_dir", "path": rel, "error": "not a directory"}
        entries = []
        for name in sorted(os.listdir(full)):
            p = os.path.join(full, name)
            entries.append({
                "name": name,
                "type": "dir" if os.path.isdir(p) else "file",
                "size": os.path.getsize(p) if os.path.isfile(p) else None,
            })
        return {"kind": "list_dir", "path": rel, "count": len(entries),
                "entries": entries}

    def _run_command(self, intent: dict, intent_id: str) -> dict:
        try:
            proc = subprocess.run(
                intent["argv"], cwd=self.workspace, timeout=10,
                capture_output=True, text=True,
            )
            exit_or_error = {"exit_code": proc.returncode}
            stdout, stderr = proc.stdout, proc.stderr
        except subprocess.TimeoutExpired:
            return {"kind": "run_command", "argv": intent["argv"],
                    "error": "timeout after 10s"}
        except OSError as e:
            return {"kind": "run_command", "argv": intent["argv"],
                    "error": f"spawn failed: {e}"}
        receipt = {"kind": "run_command", "argv": intent["argv"],
                   "stdout_ref": None, "stderr_ref": None, **exit_or_error}
        if stdout:
            receipt["stdout_ref"] = self._save_artifact(intent_id, "stdout", stdout)
            receipt["stdout_bytes"] = len(stdout.encode("utf-8"))
            receipt["stdout_preview"] = stdout[:256]
            receipt["stdout_truncated"] = len(stdout) > 256
        if stderr:
            receipt["stderr_ref"] = self._save_artifact(intent_id, "stderr", stderr)
            receipt["stderr_bytes"] = len(stderr.encode("utf-8"))
            receipt["stderr_preview"] = stderr[:256]
            receipt["stderr_truncated"] = len(stderr) > 256
        return receipt

    def _fetch_url(self, intent: dict, intent_id: str) -> dict:
        url = intent["url"]
        if self.egress is not None:
            # SPEC v3: the compiled grant, enforced at the enforcement
            # point. The monitor already decided; this closes the gap
            # between "allowed to ask" and "able to reach".
            from egress import url_allowed
            ok, reason = url_allowed(self.egress, url)
            if not ok:
                return {"kind": "fetch_url", "url": url,
                        "error": f"egress: {reason}"}
        try:
            req = urllib.request.Request(
                url, headers={"User-Agent": "harnessOS/0.2"})
            with urllib.request.urlopen(req, timeout=10) as resp:
                status = resp.status
                data = resp.read(MAX_FETCH_BODY + 1)
        except Exception as e:  # noqa: BLE001 — errors become receipts, not crashes
            return {"kind": "fetch_url", "url": url, "error": str(e)}
        if len(data) > MAX_FETCH_BODY:
            return {"kind": "fetch_url", "url": url,
                    "error": "body exceeds 1MB cap"}
        receipt = {"kind": "fetch_url", "url": url, "status": status,
                   "bytes": len(data)}
        receipt.update(self._body_payload(intent_id, "fetch", data))
        return receipt

    def reobserve(self, source_kind: str, source_ref: str):
        """Re-observation for the believe pipe's spot_reexec verifier (M5-1).
        Returns content text or None."""
        if source_kind == "web":
            try:
                req = urllib.request.Request(
                    source_ref, headers={"User-Agent": "harnessOS/0.2"})
                with urllib.request.urlopen(req, timeout=10) as resp:
                    return resp.read(MAX_FETCH_BODY + 1).decode(
                        "utf-8", errors="replace")
            except Exception:  # noqa: BLE001 — verifier handles failures
                return None
        if source_kind == "file-external" and os.path.isfile(source_ref):
            with open(source_ref) as f:
                return f.read()
        if source_kind == "sensor" and self.device_bus is not None:
            # re-observation for the cross-sensor verifier: read the
            # declared partner directly from the bus, never from the claim
            device, _, reading = source_ref.partition(".")
            device_def = self.device_bus.device(device)
            cross = (device_def or {}).get("cross_check") or {}
            partner_value = self.device_bus.paired_value(device, reading)
            if partner_value is None:
                return None
            return json.dumps({"value": partner_value,
                               "tolerance": cross.get("tolerance")})
        return None

    def _body_payload(self, intent_id: str, label: str, data: bytes) -> dict:
        """Pass-by-reference rule (SPEC v2): bodies at or under INLINE_LIMIT
        stay inline; larger bodies are stored whole under artifacts/ and the
        receipt carries a handle — ref + preview, never the bytes."""
        if len(data) <= INLINE_LIMIT:
            return {"content": data.decode("utf-8", errors="replace"),
                    "bytes": len(data)}
        ref = f"artifacts/{intent_id}.{label}.txt"
        with open(os.path.join(self.workspace, ref), "wb") as f:
            f.write(data)
        return {"ref": ref, "bytes": len(data),
                "preview": data[:PREVIEW_CHARS].decode("utf-8",
                                                       errors="replace"),
                "truncated": True}

    def _save_artifact(self, intent_id: str, stream: str, content: str) -> str:
        ref = f"artifacts/{intent_id}.{stream}.txt"
        with open(os.path.join(self.workspace, ref), "w") as f:
            f.write(content)
        return ref


    def _model_merge(self, intent: dict, run_id) -> dict:
        """M10-4: weighted linear soup of verified adapters."""
        if self.run_manager is None:
            return {"kind": "model_merge", "error": "no run manager"}
        registry = self.run_manager.registry
        adapters = []
        for name in intent.get("adapter_names", []):
            art = registry.by_name(name)
            if art is None or art["kind"] not in ("model", "adapter"):
                return {"kind": "model_merge",
                        "error": f"unknown model {name!r}"}
            adapters.append(art)
        n = len(adapters)
        weights = [float(w) for w in intent.get("weights", [1.0 / n] * n)]
        total = sum(weights)
        merged_w = sum(a["content"]["weights"]["w"] * w / total
                       for a, w in zip(adapters, weights))
        merged_b = sum(a["content"]["weights"]["b"] * w / total
                       for a, w in zip(adapters, weights))
        parents = [a["artifact_id"] for a in adapters]
        registered = registry.register(
            "model", intent["merged_name"],
            {"weights": {"w": merged_w, "b": merged_b},
             "spec": intent.get("spec", {}), "dataset_name": "merged"},
            created_by=run_id or "unknown", parents=parents,
            gate={"suite_name": intent["suite_name"]}
            if intent.get("suite_name") else None)
        return {"kind": "model_merge",
                "merged_name": intent["merged_name"],
                "artifact_id": registered["artifact_id"]}
