# The Windows VM leg — bring-your-own-ISO procedure (rig-witnessed)

Licensing rule (DESIGN.md, BROKER-SEAM.md): visorOS never ships Windows or
its DLLs. The Windows half of G4 is therefore a witnessed procedure on the
rig, using **your** ISO and key; the CI half (fenced VM runtime with a free
guest, `-net none`) is `test/gate_g4.py` and runs on every push.

## Provisioning (once per machine)

1. Boot visorOS on the target; the data partition (NTFS) is already there.
2. Applications → *Add Windows compatibility*; the wizard asks for your ISO
   and key, then writes an unattended answer file (local account, telemetry
   floor, Copilot/Recall off, debloat playbook) into a new qcow2 base.
3. The guest agent auto-installs on first boot; apps appear in Start as
   they're installed inside the VM.

## The fence (host-enforced; Windows updates cannot undo it)

- VM egress traverses the visor nftables forward chain — default drop, with
  a curated allowlist (activation + Store endpoints) editable from Agent Hub;
  break-glass toggle included.
- No inbound: the VM sits on an internal bridge; only RemoteApp channels
  (localhost RDP/SPICE) reach the desktop.
- Disposable overlays: risky installers run in throwaway qcow2 overlays —
  discard = reject; commit = approve (the review-card flow, G5 journal
  records for every VM effect at the broker seam).

## What is proven in CI vs on the rig

| Claim | Proof |
|---|---|
| A VM boots inside the appliance | `g4.vm_boot ok` (every push) |
| Guest has no un-fenced egress path | `-net none` structural + forward-drop live (G2) |
| Real Windows runs the hard cases | rig-witnessed BYO-ISO session; evidence screenshots to docs/screenshots/ |
| Snapshot/rollback of VM state | qcow2 overlay cycle, same machinery as G3's proven A/B loop |
