"""The monitor: pure decision procedure. Frozen contract: SPEC.md v2.

decide() has no I/O, no logging, no side effects. Denied decisions are decisions
too — the caller journals them. URL parsing and private-range checks are
computation, not I/O.
"""

import ipaddress
from urllib.parse import urlparse

from archspec import SpecOverBudget, check_budget, validate_spec
from attenuate import check_grant, child_grant_ok
from devices import validate_command
from modes import suspended_in

WORKSPACE_ROOT_GRANT = "workspace-root"
READ_PATH_GRANT = "read-path"


def _deny(reason: str) -> dict:
    return {"decision": "deny", "reason": reason}


def _admit(capability: str, reason: str) -> dict:
    return {"decision": "admit", "capability": capability, "reason": reason}


_SAFE_COMPONENT = __import__("re").compile(r"^[A-Za-z0-9._@ +{}\[\]-]+$")


def _path_error(path) -> str:
    """M29-2: fail-closed path validation. After backslash
    normalization, every component must be a plain safe name — traversal,
    absolute paths, percent-encoding, unicode look-alikes, null bytes,
    tildes, and oversized paths are all denied. Containment is also
    enforced by the effector; this is the second lock on the same door."""
    if not isinstance(path, str) or not path:
        return "requires a non-empty path"
    if len(path) > 512:
        return "path too long"
    if path.startswith("/"):
        return "absolute path"
    for part in path.replace("\\", "/").split("/"):
        if part in ("", ".", ".."):
            return "path traversal or empty component not allowed"
        if not _SAFE_COMPONENT.match(part):
            return "unsafe characters in path component"
    return ""


def _under_allowed_root(path: str, roots) -> bool:
    for root in roots or []:
        root = str(root).rstrip("/")
        if path == root or path.startswith(root + "/"):
            return True
    return False


def _fetch_decision(intent: dict, caps: dict) -> dict:
    url = intent.get("url")
    if not isinstance(url, str) or not url:
        return _deny("fetch_url requires a url")
    try:
        parsed = urlparse(url)
    except ValueError:
        return _deny("url is not parseable")
    if parsed.scheme not in ("http", "https"):
        return _deny(f"scheme {parsed.scheme!r} not allowed (http/https only)")
    host = parsed.hostname
    if not host:
        return _deny("url has no host")
    try:
        port = parsed.port or (80 if parsed.scheme == "http" else 443)
    except ValueError:
        return _deny("url has an invalid port")

    restricted = False
    try:
        ip = ipaddress.ip_address(host)
        restricted = (ip.is_private or ip.is_loopback or ip.is_link_local
                      or ip.is_reserved or ip.is_multicast)
    except ValueError:
        lowered = host.lower()
        restricted = lowered == "localhost" or lowered.endswith(".localhost") \
            or lowered.endswith(".local")

    explicitly_allowed = False
    for entry in _as_list(caps.get("allow_domains")):
        entry = str(entry)
        ehost, _, eport = entry.partition(":")
        if ehost != host:
            continue
        if not eport or int(eport) == port:
            explicitly_allowed = True
            break

    if restricted and not explicitly_allowed:
        return _deny(f"host {host} is private/loopback and not explicitly "
                     f"allowed in allow_domains")
    if not explicitly_allowed:
        return _deny(f"domain {host} not in allow_domains")
    return _admit(f"domain:{host}:{port}", f"{host}:{port} matches allow_domains")


def _as_list(value):
    """List capabilities must be lists; anything else (bools, strings)
    is treated as "not granted" — fail closed instead of crashing."""
    return value if isinstance(value, list) else []


def _spawn_decision(intent: dict, caps: dict) -> dict:
    if not caps.get("allow_spawn"):
        return _deny("spawn not granted")
    child = intent.get("child_capabilities")
    if not isinstance(child, dict):
        return _deny("spawn_run requires a child_capabilities object")
    for list_key in ("allow_commands", "allow_read_paths", "allow_domains"):
        parent_list = _as_list(caps.get(list_key))
        child_list = _as_list(child.get(list_key))
        if not set(child_list) <= set(parent_list):
            return _deny("capability escalation denied")
    if child.get("allow_spawn"):
        return _deny("capability escalation denied")
    # SPEC v3: a child's budget grant must fit inside the parent's
    # remaining budget — attenuation may only shrink, and never against
    # wall time (see attenuate.py).
    if caps.get("grant") is not None:
        reason = child_grant_ok(caps["grant"], caps.get("_usage") or {},
                                child.get("grant"))
        if reason:
            return _deny(reason)
    return _admit("spawn", "child capabilities are a subset of the parent's")


def decide(intent: dict, capabilities: dict) -> dict:
    """Public monitor entry: pure decision + policy escalation to `ask` when
    the run's `ask_on` policy lists this intent kind (M5-3).

    M25-1: a verified policy pack's rules are consulted first — a pack
    `deny` or `ask` WINS (the reason names the pack and rule so explain
    can reconstruct it from the journal); a pack `admit` falls through to
    the default checks, because the pack may never grant what the
    capabilities do not (defense in depth).

    M23-3: unattended runs (schedules, triggers, events) cannot block on
    the human queue — an `ask` either matches `ask_preapproved` intent
    kinds and admits, or fails closed as a denial.

    M29-1: the monitor is TOTAL — every input shape gets a decision,
    never an exception. Malformed payloads fail closed."""
    if not isinstance(intent, dict):
        return {"decision": "deny",
                "reason": "intent must be an object"}
    if capabilities is not None and not isinstance(capabilities, dict):
        return {"decision": "deny", "reason": "capabilities must be an "
                                              "object"}
    try:
        return _decide(intent, capabilities)
    except Exception as e:  # noqa: BLE001 — totality is the contract
        return {"decision": "deny",
                "reason": f"malformed intent rejected "
                          f"({type(e).__name__})"}


def _decide(intent: dict, capabilities: dict) -> dict:
    rules = (capabilities or {}).get("_policy_rules")
    if rules:
        pack_name = (capabilities or {}).get("policy_pack") or "?"
        from policy import evaluate_policy
        verdict = evaluate_policy(rules, intent)
        if verdict["matched"] is not None and \
                verdict["decision"] in ("deny", "ask"):
            return {"decision": verdict["decision"],
                    "reason": f"policy {pack_name!r} rule "
                              f"{verdict['matched']}: {verdict['reason']}"
                              .rstrip(": ")}
    result = _decide_raw(intent, capabilities)
    ask_on = (capabilities or {}).get("ask_on") or {}
    if result["decision"] == "deny" \
            and intent.get("kind") in ask_on.get("intents", []):
        result = {"decision": "ask", "reason": result["reason"]}
    if result["decision"] == "ask":
        if (capabilities or {}).get("unattended"):
            if intent.get("kind") in \
                    (capabilities.get("ask_preapproved") or []):
                return {"decision": "admit",
                        "grant": "pre-approved",
                        "reason": "intent kind pre-approved for "
                                  "unattended runs"}
            return {"decision": "deny",
                    "reason": "unattended run: ask cannot be answered "
                              "(fail-closed)"}
    return result


def _decide_raw(intent: dict, capabilities: dict) -> dict:
    caps = capabilities if isinstance(capabilities, dict) else {}
    kind = intent.get("kind")

    # SPEC v3: the degradation ladder — the mode suspends intent kinds
    # before any capability is even consulted. The mode is injected as a
    # private key (`_mode`) by the caller; it never enters the journal.
    mode = caps.get("_mode")
    if mode and kind in suspended_in(mode):
        return _deny(f"node mode {mode!r} suspends {kind!r} "
                     f"(degradation ladder)")

    # SPEC v3: budget attenuation — a delegated grant is bounded by
    # journaled usage (effects/tokens), never by wall time. `_usage` is
    # journal-derived data injected by the caller; this stays pure.
    grant = caps.get("grant")
    if grant is not None and kind not in ("memory.recall", "run.wait"):
        reason = check_grant(grant, caps.get("_usage") or {})
        if reason:
            return _deny(reason)

    if kind == "write_file":
        err = _path_error(intent.get("path"))
        if err:
            return _deny(err)
        return _admit(WORKSPACE_ROOT_GRANT, "relative path within run workspace")

    if kind in ("read_file", "list_dir"):
        path = intent.get("path") or ""
        if kind == "read_file" and not path:
            return _deny("read_file requires a non-empty path")
        if not path:
            return _admit(WORKSPACE_ROOT_GRANT, "workspace root listing")
        err = _path_error(path)
        if err == "" :
            return _admit(WORKSPACE_ROOT_GRANT, "relative path within run workspace")
        if err == "absolute path" and isinstance(path, str) \
                and _under_allowed_root(path, caps.get("allow_read_paths")):
            return _admit(READ_PATH_GRANT, "absolute path under allow_read_paths")
        return _deny(err)

    if kind == "run_command":
        argv = intent.get("argv")
        if not isinstance(argv, list) or not argv or \
                not all(isinstance(a, str) for a in argv):
            return _deny("run_command requires a non-empty argv of strings")
        program = argv[0]
        if program in _as_list(caps.get("allow_commands")):
            return _admit(f"command:{program}",
                          f"program {program!r} in allow_commands")
        return _deny(f"program {program!r} not in allow_commands")

    if kind == "fetch_url":
        return _fetch_decision(intent, caps)

    if kind == "spawn_run":
        return _spawn_decision(intent, caps)

    if kind == "train.start":
        if not caps.get("allow_train"):
            return _deny("training not granted")
        if intent.get("dataset_name") not in (caps.get("allow_datasets") or []):
            return _deny(f"dataset {intent.get('dataset_name')!r} "
                         f"not in allow_datasets")
        spec = intent.get("spec")
        try:
            validate_spec(spec)
        except ValueError as e:
            return _deny(f"invalid spec: {e}")
        try:
            check_budget(spec, caps.get("max_train_params", 10 ** 9))
        except SpecOverBudget as e:
            return _deny(f"spec over budget: {e}")
        return _admit("train", "training granted; spec within budget")

    if kind == "train.finetune":
        if not caps.get("allow_train"):
            return _deny("training not granted")
        if intent.get("dataset_name") not in (caps.get("allow_datasets") or []):
            return _deny(f"dataset {intent.get('dataset_name')!r} "
                         f"not in allow_datasets")
        access = (caps.get("model_access") or {}) \
            .get(intent.get("parent_name"))
        if access not in ("verified", "creator"):
            return _deny("parent model quarantined")
        if not isinstance(intent.get("suite_name"), str) or \
                not intent.get("suite_name"):
            return _deny("train.finetune requires suite_name")
        return _admit("train", "fine-tune granted; parent accessible")

    if kind == "eval.run":
        if not caps.get("allow_eval"):
            return _deny("eval not granted")
        return _admit("eval", "evaluation granted")

    if kind == "model.infer":
        access = (caps.get("model_access") or {}) \
            .get(intent.get("model_name"))
        if access in ("verified", "creator"):
            return _admit(f"model:{intent.get('model_name')}",
                          f"model access {access}")
        return _deny("model quarantined")

    if kind == "model.merge":
        access = (caps.get("model_access") or {})
        for name in intent.get("adapter_names", []):
            if access.get(name) not in ("verified", "creator"):
                return _deny(f"adapter {name!r} is not accessible")
        if not caps.get("allow_train"):
            return _deny("training not granted")
        return _admit("merge", "all adapters accessible and verified")

    if kind == "model.route":
        if intent.get("router_name") not in (caps.get("allow_routers") or []):
            return _deny(f"router {intent.get('router_name')!r} "
                         f"not in allow_routers")
        return _admit(f"router:{intent.get('router_name')}",
                      "router granted")

    if kind == "memory.recall":
        if not caps.get("allow_memory"):
            return _deny("memory recall not granted")
        return _admit("memory", "recall granted")

    if kind == "skill.run":
        skill_name = intent.get("skill_name")
        if skill_name not in _as_list(caps.get("allow_skills")):
            return _deny(f"skill {skill_name!r} not in allow_skills")
        required = (caps.get("skill_required") or {}).get(skill_name)
        if required is None:
            return _deny("skill unknown")
        for list_key in ("allow_commands", "allow_read_paths",
                         "allow_domains"):
            if not set(required.get(list_key) or []) <= \
                    set(caps.get(list_key) or []):
                return _deny("capability escalation denied")
        return _admit(f"skill:{skill_name}",
                      "skill granted; capabilities narrowed")

    if kind == "agent.negotiate":
        if not caps.get("allow_negotiate"):
            return _deny("negotiation not granted")
        return _admit("negotiate", "negotiation granted")

    if kind == "agent.message":
        if not caps.get("allow_messages"):
            return _deny("messaging not granted")
        return _admit("message", "messaging granted")

    if kind == "run.wait":
        # M23-2: parking is benign — the run suspends itself on a named
        # event; the event's firing is what resumes it
        return _admit("run.wait",
                      f"park on event {intent.get('event')!r}")

    if kind == "run.fork":
        if not caps.get("allow_fork"):
            return _deny("fork not granted")
        from_seq = intent.get("from_seq")
        if not isinstance(from_seq, int) or isinstance(from_seq, bool) \
                or from_seq < 0:
            return _deny("run.fork requires a non-negative integer from_seq")
        return _admit("fork", "fork granted")

    if kind == "package.install":
        if not caps.get("allow_install"):
            return _deny("install not granted")
        return _admit("install", "package install granted")

    if kind == "device.command":
        # SPEC v3: typed device capabilities. The catalog is injected as
        # data (`_devices`) — the decision is computation over the
        # declaration, still pure. Irreversible commands are denied
        # outright; the existing ask_on escalation routes that denial to
        # the human (fail-closed default: no ask_on entry, no fire).
        device_name = intent.get("device")
        if device_name not in _as_list(caps.get("allow_devices")):
            return _deny(f"device {device_name!r} not in allow_devices")
        catalog = caps.get("_devices") or {}
        device = catalog.get(device_name) if isinstance(catalog, dict) \
            else None
        if device is None:
            return _deny(f"device {device_name!r} not in the catalog")
        err = validate_command(device, intent.get("command"),
                               intent.get("args"))
        if err:
            return _deny(err)
        if not device.get("reversible", True):
            return _deny(f"command {intent.get('command')!r} on "
                         f"{device_name!r} is irreversible — requires "
                         f"human approval (add device.command to "
                         f"ask_on.intents)")
        return _admit(f"device:{device_name}:{intent.get('command')}",
                      "reversible device command within schema")

    if kind == "device.read":
        device_name = intent.get("device")
        if device_name not in _as_list(caps.get("allow_devices")):
            return _deny(f"device {device_name!r} not in allow_devices")
        catalog = caps.get("_devices") or {}
        device = catalog.get(device_name) if isinstance(catalog, dict) \
            else None
        if device is None:
            return _deny(f"device {device_name!r} not in the catalog")
        if intent.get("reading") not in (device.get("reads") or {}):
            return _deny(f"device {device_name!r} has no reading "
                         f"{intent.get('reading')!r}")
        return _admit(f"device:{device_name}:read",
                      "sensor reading within declared bounds")

    if kind == "update.apply":
        if not caps.get("allow_update"):
            return _deny("self-update not granted")
        from selfupdate import validate_manifest
        err = validate_manifest(intent.get("manifest"))
        if err:
            return _deny(err)
        return _admit("update", "self-update granted; A/B slot flip")

    return _deny("unknown intent kind")
