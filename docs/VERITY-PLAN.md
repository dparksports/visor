# dm-verity root — the plan (G3's immutability promise, finished)

The G3 exit criterion says "squashfs read-only root"; today's A/B slots
are rw ext4 dd-copies — atomic, but not tamper-evident. This is the
deliberate path to a verified root. Tracked as Iteration 9.

**Landed Day 11 (it9 v1)** — rungs 1, 2 and 4 below are DONE and
witnessed on every build (local_verify phase 4 + the CI verity step):
the initramfs local-block hook ships veritysetup + dm modules and opens
the verified mapper; the root hash is pinned on the kernel cmdline; the
tamper test corrupts the root hash block and asserts the kernel-named
refusal ("metadata block 0 is corrupted", no login). The hashtree is a
raw partition p3 (PARTLABEL=visor-hashtree), built by scripts/
mk_verity.sh. Remaining: rung 3 (squashfs + overlay so the gates run on
the verified base) and per-slot hash pinning for the G3 disk; UKI
signing closes the unsigned-ESP gap when Secure Boot lands. See
PROGRESS Day 11 for the twelve rounds.

## Target shape

```
ESP:   systemd-boot UKI (Iteration 8) with ro root + dm-verity args
root:  squashfs (compressed, deterministic build) + hashtree
boot:  veritysetup open <dev> root_hash  →  /dev/mapper/root
       mount -o ro /dev/mapper/root /
data:  NTFS partition (sda3 today) — the only writable persistence
meta:  A/B slot flag (sda4) — verity hashes pinned per slot in the ESP
```

A tampered byte anywhere in the root image fails the hashtree at mount:
the machine refuses to boot rather than booting compromised. Updates
become: build new squashfs + hashtree → write inactive slot → pin the
new root hash in the ESP entry → flip the flag (existing G3 machinery).

## Open toolchain questions (in order)

1. **initramfs integration.** The image boots Debian's initramfs-tools;
   verity open must happen in initramfs (local-bottom hook shipping
   veritysetup + the pinned hash). Initramfs-tools hooks are a Debian
   package concern (initramfs-tools-core provides the crypto hooks?).
2. **Where the root hash lives.** In the UKI cmdline (visible, e.g.
   `root=/dev/sda1 ro verityhash=...`)? Or in a signed UKI itself
   (KernelCommandLine + PCR expected values)? v-verity: cmdline pin
   first; UKI signing when the Secure Boot story lands.
3. **squashfs via mkosi.** mkosi builds ext4 roots today; the squashfs
   layer comes from `mksquashfs` over the built root (CI step) — the
   GPT layout then carries squashfs partitions instead of ext4 (A/B
   twins of a read-only format shrink the update story to copy+pin).
4. **The G3 gate extension.** boot_test on both slots must FAIL the
   boot when a root byte is flipped (the tamper test is the exit
   criterion — a verity root that boots tampered is worse than none).

## What is proven already (v0, this iteration)

The precondition: the image boots to userspace with `ro` on the root
(read-only root mount, login prompt alive on serial) — asserted in CI
on every push. Everything the fence and gates know about the root's
writability is now explicit.
