# visorOS Design — v0.1 (frozen for Iteration 0+)

The architecture decisions, frozen the way harnessOS freezes its protocol:
implementations are disposable, this document is the contract. Changes require
an entry in PROGRESS.md and a version bump.

## 1. What visorOS is

A **Linux-kernel appliance** with a Windows-polished human surface and
harnessOS as its agent trust kernel. Four product pillars, in priority order:

1. **Ridiculous speed**: sub-second kernel-to-init marker (0.38 s today on the
   rig under WHPX), no distro weight, immutable root cached in RAM.
2. **Quarter-gig idle**: zero background services; the browser is the only
   large citizen. Budget: ≤ 300 MiB idle at G2, ≤ 400 MiB at G5 (broker adds
   its journal service).
3. **Bar-none security**: default-deny egress, per-agent capability grants,
   immutable base, agents never touch the real root. Attackers on-prem and on
   the network face a machine with no listening services, an A/B immutable
   root, and an append-only hash-chained audit journal.
4. **Agent-first**: agents are processes with badges. harnessOS's monitor
   decides, effectors execute, the journal records; the desktop renders review
   cards and the Timeline from journal records.

## 2. Layering (the one diagram that matters)

```
┌──────────────────────────────────────────────────────────────┐
│ human surface: Fluent Wayland shell (labwc → own compositor) │
├──────────────────────────────────────────────────────────────┤
│ windows runtime: KVM VM appliance (G4) — Wine rejected       │
├──────────────────────────────────────────────────────────────┤
│ agent runtime: harnessOS as a service — monitor, ledger,     │
│ effectors; visor consumes the frozen protocol, never forks   │
├──────────────────────────────────────────────────────────────┤
│ appliance base: read-only squashfs root, A/B, atomic updates │
├──────────────────────────────────────────────────────────────┤
│ kernel: Debian LTS, trimmed config over time, hardening on   │
└──────────────────────────────────────────────────────────────┘
```

Decision record (why this shape):
- **Linux kernel**: NTFS/exFAT native, drivers exist, KVM for the Windows
  leg. From-scratch (ReactOS path) and harnessOS-on-metal as the *desktop*
  host are both rejected for the driver/decade wall; harnessOS metal stays
  the edge-runtime leg of its own project.
- **No Wine**: 100%-compat Windows via a governed VM beats 80%-compat
  in-process translation for a product whose pitch is containment. The VM is
  an effector class in harnessOS terms.
- **glibc base (Debian)** for the full image: the dev story (dotnet SDK,
  MinGW/xwin cross) is first-class; musl stays for the init/boot leg where
  static universality wins.

## 3. The two legs (mirrors harnessOS's two-OS gate)

| Leg | Runs | Proves |
|---|---|---|
| **boot leg** | rig (Windows + QEMU 11.1 + WHPX) and CI | kernel + own init + marker contract + measured boot |
| **appliance leg** | CI (ubuntu runner, mkosi) | full desktop image boots, gates G2+ |

Both legs must stay green on every push — same discipline as the harnessOS
byte-diff oracle: two environments, one contract.

## 4. Security model (G1+)

- **Network**: nftables default-deny egress; allowlist per identity (user
  session, harnessOS broker, VM). No inbound listeners; SSH is opt-in via a
  grant, never default.
- **Kernel**: lockdown=confidentiality, module loading disabled after boot,
  dmesg_restrict, kptr_restrict, slab freelist randomization, BPF locked to
  none where possible. See `config/sysctl/` and the G1 gate script.
- **Agents**: bubblewrap namespaces; capabilities admitted only by the
  harnessOS monitor; egress only through the broker's allowlist; every effect
  lands in the hash-chained journal.
- **Updates**: A/B slots + boot-time verification; a bad update is a rollback,
  not an incident.

## 5. Non-goals (explicit)

- Running UWP/Store apps anywhere but the VM.
- Skinning GNOME/KDE — the shell is assembled (labwc) then owned.
- Federated harnessOS features in-image before G6 (they exist upstream; the
  desktop consumes the core first).
- Any telemetry, any account, any phone-home. Forever.
