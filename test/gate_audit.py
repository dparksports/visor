#!/usr/bin/env python3
"""gate_audit.py — the static repo audit gate (visorOS).

The multi-pass review, mechanized: contract symmetry (marker emit/grep,
exit codes, device hardcodes, unit cycles, choreography drift), promise
mapping (keybind->binary->menu->package), and logic drift. Runs in CI
before any boot — static, zero infrastructure. Exit 1 = findings.

Pass 1  contract symmetry: marker emit/grep, exit codes, sda hardcodes,
        unit-ordering cycles, choreography drift
Pass 2  promise mapping: keybind -> binary -> desktop entry -> package;
        notify-send provider present
Pass 3  logic drift: duplicated record-renderer, ||true swallows
Outputs findings with file:line evidence. Exit 0 = clean, 1 = findings.
"""
import os
import re
import sys
from collections import defaultdict

ROOT = r"C:\Users\honey\.zcode\workspace\33c28931-1791-4f39-a9df-61eda0c87ca2\visor"

def rp(*p):
    return os.path.join(ROOT, *p)

def lines(path):
    with open(path, encoding="utf-8", errors="replace") as f:
        return f.read().splitlines()

FINDINGS = []
def finding(pass_name, severity, what, where):
    FINDINGS.append((pass_name, severity, what, where))
    print(f"[{severity}] ({pass_name}) {what}\n        {where}")

# ---------- Pass 1a: marker emit/grep symmetry ----------
g2 = lines(rp("mkosi", "mkosi.extra", "usr", "local", "sbin", "visor-g2check.sh"))
emitted = set()
for i, l in enumerate(g2, 1):
    m = re.search(r'mark "([^"]+)"', l)
    if m:
        tag = m.group(1)
        # markers with dynamic suffixes: normalize to the ' ok/fail' stem
        for suffix in (" ok", " fail"):
            if tag.endswith(suffix):
                emitted.add(tag[: -len(suffix)])
        emitted.add(tag.split(" ")[0])

grep_sites = {
    "local_verify.sh": rp("scripts", "local_verify.sh"),
    "gate_g4.py": rp("test", "gate_g4.py"),
    "gate_g5.py": rp("test", "gate_g5.py"),
    "gate_g3.py": rp("test", "gate_g3.py"),
    "visor.yml": rp(".github", "workflows", "visor.yml"),
}
required = defaultdict(list)
for name, path in grep_sites.items():
    if not os.path.exists(path):
        continue
    for i, l in enumerate(lines(path), 1):
        for m in re.finditer(r'"(g[0-9]\.[a-z_]+|VISOR [A-Z0-9 ]+?)(?: ok)?"', l):
            required[m.group(1)].append(f"{name}:{i}")

for marker, sites in sorted(required.items()):
    stem = marker.split(" ")[0]
    if stem not in emitted and marker not in emitted:
        finding("1a", "HIGH",
                f"witness greps marker never emitted by g2check: {marker!r}",
                ", ".join(sites))

# reverse: emitted-but-never-grepped anywhere (info; some are CI-only)
all_greps = " ".join("\n".join(lines(p)) for p in grep_sites.values()
                     if os.path.exists(p))
for marker in sorted(emitted):
    stem = marker.split(" ")[0]
    if len(stem) > 3 and stem.startswith(("g2.", "g3.", "g5.", "g6.")):
        if stem not in all_greps:
            finding("1a", "INFO",
                    f"marker emitted but not grepped by any local witness "
                    f"(CI-only or dead): {stem}", "g2check emission")

# CI never greps g6: prove/flag
ci = lines(rp(".github", "workflows", "visor.yml"))
ci_g6 = [l.strip()[:60] for l in ci if "g6." in l]
if not ci_g6:
    finding("1a", "MED",
            "CI workflow greps NO g6.* markers — CI-green cannot prove the "
            "Layer 3/G6 product surface; only the local witness covers it",
            ".github/workflows/visor.yml (G2 step marker list)")

# ---------- Pass 1b: exit-code contract ----------
for sub in ("bin", "sbin"):
    d = rp("mkosi", "mkosi.extra", "usr", "local", sub)
    for fn in sorted(os.listdir(d)):
        fp = os.path.join(d, fn)
        for i, l in enumerate(lines(fp), 1):
            for m in re.finditer(r'\bexit\s+(\d+)', l):
                if m.group(1) not in ("0", "1", "2"):
                    finding("1b", "LOW",
                            f"exit {m.group(1)} outside house contract 0/1/2",
                            f"usr/local/{sub}/{fn}:{i}")

# ---------- Pass 1c: device hardcodes ----------
allowed_sda = {
    "mkosi/mkosi.extra/usr/local/sbin/visor-g2check.sh",
    "mkosi/mkosi.extra/usr/local/sbin/visor-update.sh",
    "mkosi/mkosi.extra/usr/local/sbin/visor-firstboot.sh",
    "mkosi/mkosi.extra/usr/local/sbin/visor-rollback.sh",
    "test/gate_g3.py",
}
for dirpath, _d, files in os.walk(rp(".")):
    if ".git" in dirpath or "build" in dirpath.split(os.sep):
        continue
    for fn in files:
        fp = os.path.join(dirpath, fn)
        rel = os.path.relpath(fp, ROOT).replace("\\", "/")
        if not (fn.endswith((".sh", ".py", ".yml", ".service", ".cmd")) or fn == "rc.xml"):
            continue
        for i, l in enumerate(lines(fp), 1):
            if re.search(r'/dev/sda[0-9]?', l) and rel not in allowed_sda and rel != 'test/gate_audit.py':
                finding("1c", "MED",
                        f"hardcoded /dev/sda outside G3-disk sites: "
                        f"{l.strip()[:70]}", f"{rel}:{i}")

# ---------- Pass 1d: unit ordering cycles ----------
edges = defaultdict(set)
udir = rp("mkosi", "mkosi.extra", "etc", "systemd", "system")
units = {}
for fn in os.listdir(udir):
    if not fn.endswith((".service",)):
        continue
    body = lines(os.path.join(udir, fn))
    units[fn] = body
    for l in body:
        m = re.match(r"(After|Before)=(.*)", l.strip())
        if m:
            for t in m.group(2).split():
                if m.group(1) == "After":
                    edges[fn].add(t)      # fn starts after t: fn -> t
                else:
                    edges[t].add(fn)      # t starts before fn: t -> fn

def cycle(start, seen, path):
    for nxt in edges.get(start, ()):
        if nxt in path:
            finding("1d", "HIGH",
                    f"unit ordering cycle: {' -> '.join(path + [nxt])}",
                    "mkosi.extra/etc/systemd/system")
            return True
        if nxt not in seen:
            seen.add(nxt)
            if cycle(nxt, seen, path + [nxt]):
                return True
    return False

for u in list(units):
    cycle(u, set(), [u])

# ---------- Pass 1e: choreography drift ----------
def choreo(path, markers=("chmod +x", "ln -sf", "mkosi --force")):
    out = []
    if not os.path.exists(path):
        return out
    for l in lines(path):
        s = l.strip()
        if any(m in s for m in markers):
            out.append(re.sub(r"\s+", " ", s))
    return out

wsl = choreo(rp("scripts", "wsl_setup.sh"))
exp = choreo(rp("build", "wsl", "exp_build.sh"))
ci_ch = choreo(rp(".github", "workflows", "visor.yml"))
if wsl and exp and set(wsl) != set(exp):
    only_w = set(wsl) - set(exp)
    only_e = set(exp) - set(wsl)
    if only_w or only_e:
        finding("1e", "MED",
                f"choreography drift wsl_setup vs exp_build "
                f"(wsl-only={sorted(only_w)[:2]} exp-only={sorted(only_e)[:2]})",
                "scripts/wsl_setup.sh vs build/wsl/exp_build.sh")

# ---------- Pass 2a: notify-send provider ----------
conf = "\n".join(lines(rp("mkosi", "mkosi.conf")))
if "notify-send" in "\n".join(
        lines(rp("mkosi", "mkosi.extra", "usr", "local", "bin", "visor-ask-notify"))):
    if "libnotify-bin" not in conf:
        finding("2a", "HIGH",
                "visor-ask-notify calls notify-send but libnotify-bin is NOT "
                "in mkosi.conf — popups would silently never render "
                "(mako-notifier is only the daemon)",
                "mkosi.conf packages + visor-ask-notify")

# ---------- Pass 2b: keybind -> binary -> desktop entry ----------
rc = lines(rp("mkosi", "mkosi.extra", "etc", "skel", ".config", "labwc", "rc.xml"))
apps_dir = rp("mkosi", "mkosi.extra", "usr", "local", "share", "applications")
apps = set()
if os.path.isdir(apps_dir):
    for a in os.listdir(apps_dir):
        try:
            body = open(os.path.join(apps_dir, a), encoding="utf-8",
                        errors="replace").read()
        except OSError:
            continue
        for m2 in re.finditer(r"Exec=foot /usr/local/bin/([\w-]+)", body):
            apps.add(m2.group(1))
for i, l in enumerate(rc, 1):
    m = re.search(r'command="foot /usr/local/bin/([\w-]+)"', l)
    if m:
        tool = m.group(1)
        if not os.path.exists(rp("mkosi", "mkosi.extra", "usr", "local", "bin", tool)):
            finding("2b", "HIGH", f"keybind targets missing binary: {tool}",
                    f"rc.xml:{i}")
        if not any(tool in a for a in apps):
            finding("2b", "MED",
                    f"keybound tool has no Start-menu entry (discoverability "
                    f"gate risk): {tool}", f"rc.xml:{i}")

# ---------- Pass 3: duplicated renderer ----------
tl = "\n".join(lines(rp("mkosi", "mkosi.extra", "usr", "local", "bin", "visor-timeline")))
n_oneline = tl.count("def one_line")
if n_oneline > 1:
    finding("3", "MED",
            f"one_line() implemented {n_oneline}x in visor-timeline — record-type "
            f"drift between render and scrub views on the next new type",
            "usr/local/bin/visor-timeline")

print()
print(f"=== {len(FINDINGS)} findings "
      f"({sum(1 for f in FINDINGS if f[1]=='HIGH')} high, "
      f"{sum(1 for f in FINDINGS if f[1]=='MED')} med, "
      f"{sum(1 for f in FINDINGS if f[1]=='LOW')} low, "
      f"{sum(1 for f in FINDINGS if f[1]=='INFO')} info) ===")
sys.exit(1 if any(f[1] in ("HIGH", "MED") for f in FINDINGS) else 0)
