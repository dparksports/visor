"""Typed device capabilities (SPEC v3, M51): actuators and sensors as
first-class governed effectors.

A device is a declaration, not a driver:

    {"name": "valve-1", "kind": "actuator", "reversible": True,
     "commands": {"set": {"params": {"position": {"type": "number",
                                                  "min": 0, "max": 100}}}},
     "state": {"position": 0}}

- commands are schema-validated envelopes — an arg outside [min, max] is
  a denial, not a runtime surprise;
- `reversible: false` marks effects the world cannot un-happen (pyro
  bolts, sample ejection): the monitor denies them outright and the
  existing ask_on escalation routes the denial to the human — irreversible
  physical effects are approved, never assumed;
- sensor devices declare reading bounds and an optional cross-check pair;
  their readings enter the believe pipe as claims (source kind "sensor"),
  so a spoofed or drifted sensor is quarantined by the same machinery as
  a poisoned web page.

SimBus executes the declarations against a JSON state file inside the
run workspace — a pure-side-effect sandbox standing in for the real bus
(I2C/GPIO drivers slot behind the same command/read contract).
"""

import json
import os

# The reference catalog: two cross-checked thermometers and two actuators,
# one reversible, one not.
REFERENCE_CATALOG = {
    "therm-a": {
        "name": "therm-a", "kind": "sensor", "reversible": True,
        "reads": {"temperature": {"min": -40, "max": 125, "unit": "C"}},
        "cross_check": {"with": "therm-b", "quantity": "temperature",
                        "tolerance": 2.0},
        "state": {"temperature": 21.5},
    },
    "therm-b": {
        "name": "therm-b", "kind": "sensor", "reversible": True,
        "reads": {"temperature": {"min": -40, "max": 125, "unit": "C"}},
        "state": {"temperature": 21.7},
    },
    "valve-1": {
        "name": "valve-1", "kind": "actuator", "reversible": True,
        "commands": {"set": {"params": {"position": {"type": "number",
                                                     "min": 0, "max": 100}}}},
        "state": {"position": 0},
    },
    "bolt-1": {
        "name": "bolt-1", "kind": "actuator", "reversible": False,
        "commands": {"fire": {"params": {}}},
        "state": {"fired": False},
    },
}


def validate_command(device: dict, command, args) -> str:
    """'' when the command envelope is valid for the device, else the
    reason. Pure — the catalog is data, the check is computation."""
    if not isinstance(device, dict):
        return "device not in catalog"
    commands = device.get("commands") or {}
    if not isinstance(command, str) or command not in commands:
        return (f"command {command!r} not declared for device "
                f"{device.get('name')!r}")
    if args is None:
        args = {}
    if not isinstance(args, dict):
        return "args must be an object"
    spec = commands[command] or {}
    params = spec.get("params") or {}
    for name, rule in params.items():
        if name not in args:
            return f"missing param {name!r}"
        value = args[name]
        ptype = rule.get("type", "number")
        if ptype == "number":
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                return f"param {name!r} must be a number"
            if rule.get("min") is not None and value < rule["min"]:
                return (f"param {name!r}={value} below min {rule['min']}")
            if rule.get("max") is not None and value > rule["max"]:
                return (f"param {name!r}={value} above max {rule['max']}")
        elif ptype == "string":
            if not isinstance(value, str) or not value:
                return f"param {name!r} must be a non-empty string"
    for name in args:
        if name not in params:
            return f"unknown param {name!r} for command {command!r}"
    return ""


def reading_claim(device: dict, reading: str, value) -> dict:
    """The claim content for a sensor reading: value plus the declared
    bounds the plausibility verifier will check against. The bounds ride
    WITH the claim so verification is self-contained."""
    bounds = (device.get("reads") or {}).get(reading) or {}
    cross = device.get("cross_check") or {}
    return {"device": device["name"], "reading": reading, "value": value,
            "unit": bounds.get("unit"),
            "bounds": [bounds.get("min"), bounds.get("max")],
            "tolerance": cross.get("tolerance")}


class SimBus:
    """Simulated device bus. State lives in one JSON file in the run
    workspace; every command is a state transition, every read returns the
    current value. Deterministic, replayable, and safe to point tests at."""

    def __init__(self, state_path: str, catalog: dict = None):
        self.state_path = state_path
        self.catalog = catalog if catalog is not None else REFERENCE_CATALOG
        os.makedirs(os.path.dirname(os.path.abspath(state_path)),
                    exist_ok=True)
        if not os.path.exists(state_path):
            self._save({name: dict(dev.get("state") or {})
                        for name, dev in self.catalog.items()})

    def _load(self) -> dict:
        with open(self.state_path) as f:
            return json.load(f)

    def _save(self, state: dict) -> None:
        with open(self.state_path, "w") as f:
            json.dump(state, f, sort_keys=True)

    def device(self, name: str):
        return self.catalog.get(name)

    def command(self, name: str, command: str, args: dict) -> dict:
        device = self.device(name)
        if device is None:
            return {"kind": "device_command", "device": name,
                    "error": f"unknown device {name!r}"}
        err = validate_command(device, command, args)
        if err:
            return {"kind": "device_command", "device": name,
                    "command": command, "error": err}
        state = self._load()
        # transition semantics per reference command: set positions, fire
        # once, everything else is a no-op the declaration allows
        if command == "set":
            state[name]["position"] = args["position"]
        elif command == "fire":
            if state[name].get("fired"):
                return {"kind": "device_command", "device": name,
                        "command": command,
                        "error": "bolt already fired"}
            state[name]["fired"] = True
        self._save(state)
        return {"kind": "device_command", "device": name,
                "command": command, "args": args or {},
                "state_after": state[name],
                "irreversible": not device.get("reversible", True)}

    def read(self, name: str, reading: str) -> dict:
        device = self.device(name)
        if device is None:
            return {"kind": "device_read", "device": name,
                    "error": f"unknown device {name!r}"}
        reads = device.get("reads") or {}
        if reading not in reads:
            return {"kind": "device_read", "device": name,
                    "error": f"device {name!r} has no reading "
                             f"{reading!r}"}
        state = self._load()
        value = state.get(name, {}).get(reading)
        return {"kind": "device_read", "device": name, "reading": reading,
                "value": value, "unit": reads[reading].get("unit"),
                "bounds": [reads[reading].get("min"),
                           reads[reading].get("max")]}

    def paired_value(self, name: str, reading: str):
        """Latest value of the declared cross-check partner, or None. This
        is the sensor re-observation path: the verifier reads the partner
        directly from the bus, never from the claim."""
        device = self.device(name)
        cross = (device or {}).get("cross_check") or {}
        partner = cross.get("with")
        if not partner:
            return None
        state = self._load()
        return state.get(partner, {}).get(cross.get("quantity") or reading)
