# The harnessOS Broker Seam — v0 (design record for G5)

visorOS consumes [harnessOS](../../harnessOS-main) as its agent trust kernel.
This document is the seam contract: what visor may depend on, what it must
never do, and how the desktop maps onto journal records.

## The three rules

1. **Consume the protocol, never the modules.** visor talks to harnessOS as a
   service over its M17 connected surface (API/webhooks/client). SPEC.md v1
   (frozen upstream) is the contract. No visor code imports harnessOS Python.
2. **Never fork the protocol.** Desktop-driven needs go upstream as protocol
   proposals (envelope `v` bump), or they don't happen. The byte-diff oracle
   discipline upstream is the reason this OS's audit trail is worth anything;
   a fork shatters it.
3. **The desktop renders journal records; it does not decide.** Every review
   card, Timeline entry, and Agent Hub view is a projection of
   `journal.jsonl`. The only writer of decisions is the monitor; the only
   writer of effects is an effector. The shell has zero authority.

## Surface map (visor feature → harnessOS artifact)

| visor surface | harnessOS record/service |
|---|---|
| Review card (approve/edit/reject) | `intent.proposed`/`admitted`/`denied` + approvals CLI decisions |
| Timeline scrubber / undo | journal replay; `run.resumed`; overlay commits map to seq ranges |
| Agent Hub (status, grants, kill) | `harness watch`/`metrics` + per-run capabilities from `run.started` |
| Consent dialog ("wants: read ~/Downloads, net to arxiv.org, expires 18:00") | capability grant on `run.started` + attenuation records |
| Egress allowlist hot-load | `egress` module policy → `nft add element inet visor …` |
| Windows VM as effector | `run_command` intent with program `visor-vm-run` on a disposable overlay |
| Agent store install | content-addressed registry artifacts (models/skills/workflows) |

## Journal → UI projection rules (v0)

- One card per `intent.proposed` awaiting a human decision (`ask` outcomes).
- Card color tokens: `admit_green` / `deny_red` / `ask_amber` (tokens.json).
- Replay sync: VM screen recordings are keyed to journal `seq`; the witness
  renderer's narration timeline is the scrub axis.
- The daily digest is a query over the last 24 h of records — not a new
  telemetry path. Nothing leaves the machine.

## VM-as-effector sketch (G4→G5)

```
intent.proposed  { program: "visor-vm-run", args: ["--profile", "disposable",
                    "--app", "photoshop.exe", "--file", "<shared>" ] }
monitor.decide   → capabilities: vm-runner profile, virtiofs share RW, no net
                  OR net allowlist per grant; overlay depth 1; wall-clock cap
effect.executed  → receipt { overlay_id, app_exit, recording_path, seq_range }
```

The recording path and seq range are what the review card replays. Discard
overlay = reject; commit overlay = approve. At-least-once semantics are
inherited from upstream and surfaced honestly in the card ("may re-run").

## Non-goals at the seam

- No visor-side model calls. Models are broker concerns (model seam upstream).
- No federation/economy/social in-image before G6.
- No second journal. If it isn't in `journal.jsonl`, it didn't happen.
