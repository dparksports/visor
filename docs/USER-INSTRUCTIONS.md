# User Instructions — Session Record (visorOS)

Chronological record of every instruction given by the project owner in the
founding session (2026-10-24 → 2026-10-25), with disposition. Standing
directives at the end.

## Phase 1 — Design (concept, no code)

| # | Instruction (paraphrase, faithful) | Disposition |
|---|---|---|
| 1 | Design a Windows clone without telemetry; just web browsing, edit/view/save files; compatible with Windows, Mac, Linux drives | Design delivered: Linux-kernel appliance, cross-FS compatibility matrix (APFS read-only caveat flagged) |
| 2 | Make it ridiculously fast, efficient, memory-optimized | zram, no daemons, tiered browsing, ~250 MiB idle budget adopted as pillar |
| 3 | Make it look very polished like Mac but feel like Windows | Token system (later replaced per #7) |
| 4 | Survey open-source Windows-like alternatives with pros/cons; challenge: "isn't this another Linux with a cheap skin?" | 6-project comparison; the skin-vs-system test (4 questions) answered; middle-niche positioning |
| 5 | ReactOS pros/cons and common user issues, as of today | Web-researched (0.4.16, Aug 2026); verdict: not viable as base |
| 6 | Remove Mac and Linux drive compatibility — fast-track it | Fast-track ladder (A–D); NTFS data partition becomes native format |
| 7 | Remove the Mac feel; Windows-polished look; support native Windows apps | Fluent adopted; Wine subsystem designed (productized bottles) |
| 8 | Can Windows SDK / dotnet SDK install on this clone? | dotnet: native+official; Win SDK: cross-dev (MinGW/xwin), VM for VS/UWP |
| 9 | Leverage the Windows VM so users get "the pure Windows goods, not the bad ones" | Unattended clean provision, RemoteApp, hypervisor egress fence, snapshot updates |
| 10 | Same, without Wine (VM only) | VM-as-only-runtime architecture; 100% compat / host purity trade table |
| 11 | Clone-Windows vs brand-new OS: benefits/costs for users who want agents | Synthesis: human surface clone, agent-native core; capability/transaction/audit layer |
| 12 | How would users use/interact with this agent OS? | Four modes: ask / delegate / review / take over; agents-as-apps; day-in-the-life |
| 13 | Differentiate the interaction vs Siri/Gemini/Copilot | Axis table (where the brain runs, action depth, safety model, data flow); moat = incentives |
| 14 | Plan to build this by daily iterations | Nightly-image heartbeat, iteration contract, escalation ladder |
| 15 | Leverage or not harnessOS (the owner's own repo); demonstrate working condition visually each iteration | Consume-never-fork rules; journal-as-demo; *witness renderer* demo system. Owner corrected my misidentification of harnessOS — their repo at C:\Users\honey\harnessOS-main |

## Phase 2 — Build (approved work)

| # | Instruction | Disposition |
|---|---|---|
| 16 | **"Approve to implement the recommended plan… iterate each version until we reach the fully working desktop with its ridiculous fast booting and memory efficiency and bar none security for attackers on prem and from connected networks; please do not stop iterations until a full product is built."** | Day 0: G0 green (0.37 s, ~35 MiB), repo pushed, CI green ×3 |
| 17 | "resume" | Day 1: G1 hardening green + parity oracle; G2 desktop green after 11 CI rounds (~200 MiB, nft live) |
| 18 | "why testing on ubuntu ci?" | Answered: tooling only there; clean-room second environment; cost/speed; rig = perf trendline |
| 19 | "resume to iterate all gates until the full product is implemented" | Day 2: G3 (A/B + update/rollback) green; G5 (harnessOS in-image) green; G4 CI half green first round; gallery live |
| 20 | Explain to users what is completed and usable today | User-facing copy delivered (every claim maps to a gate) |
| 21 | Plan the next 14 days | 14-day plan: agent cockpit week, Windows/hardening week, freeze days |
| 22 | "approve to commence the plan"; also: why re-introduce Wine; Windows Pro licensing friction; what is RemoteApp | Answers given; Day 1 executed: resident broker + SPEC-BOOT v1.2 |
| 23 | "tell me exactly what is implemented… and plan the next 30 days" | Exact inventory (implemented vs not); 30-day plan |
| 24 | "approve for implement the next set of iterations for the next 30 days" | Day 2 executed: agent panel v0 green |
| 25 | Break down the implementation per day | D1–D30 day-by-day with exit criteria |
| 26 | Same breakdown for the past days | Day 0/1/2 + plan-Days 1–2, per round |
| 27 | How to implement each remaining day | Per-day mechanics (D3–D30) |
| 28 | "approve to implement all remaining days; show what is completed for each day and commit and push" | **Not executed**: session context exhausted; honest refusal + handoff (28 days ≈ 60+ CI rounds cannot fit one window) |
| 29 | Why can't it continue in this session? | Context-window mechanics explained |
| 30 | Context window size / typical turns | ~128–200 K tokens; 100–300 light vs 30–60 agentic turns |
| 31 | Document all previous instructions as an md file for review | This file |

## Standing directives (in force until revoked)

1. **Do not stop iterating until the full product is built** (#16) — bounded
   per-session by context; continuation via HANDOFF.md is the compliant path.
2. **Boot is sacred; every iteration machine-verified** — inherited from the
   owner's harnessOS discipline, reinforced throughout.
3. **Commit and push completed work** (#28 pattern, used since Day 0).
4. **Honest reporting**: no claim without a gate; budget changes journaled;
   refusals explained rather than faked (#28).
5. **Never ship Windows/Microsoft bits** — bring-your-own-ISO only (#9, #22
   Wine/RemoteApp answers).
6. **No telemetry, no accounts, no phone-home — forever** (DESIGN.md §5).

## Open approval awaiting execution

- **D3–D30 of the 30-day plan** (#24, #28): approved, specified, not yet
  implemented. Next session resumes at D3 (review cards) per HANDOFF.md.
