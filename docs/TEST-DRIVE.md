# Take visorOS for a test drive (no experience needed)

visorOS is a private, safety-first desktop with AI assistants built in.
Every action the assistants take is recorded in a tamper-evident log you
can read, and nothing is allowed to reach the internet unless you say so.

This guide lets you try it **inside a window on your own computer**.
Your computer is never changed, nothing is installed on it, and the
whole thing disappears when you close it. It's a test drive, not an
installation.

---

## What you need

1. **A Windows, Mac, or Linux computer** with about 5 GB of free space.
2. **Internet** — the first launch downloads the OS (about 2 GB, once).
3. **Access to the project's GitHub page** — it's private, so ask the
   owner to add you as a viewer first.

## One-time setup (about 10 minutes)

**On Windows:**

1. Install **Git for Windows** from `git-scm.com` (click Next through
   every screen — the defaults are right).
2. Install **QEMU** for Windows from `qemu.org/download/#windows`
   (during install, tick the box that says *Add to PATH*).
3. Install **GitHub CLI** from `cli.github.com`, then open **Git Bash**
   (it's in your Start menu) and type: `gh auth login` — follow the
   prompts, choose GitHub.com → Login with a web browser.

**On Mac:** install Homebrew, then in Terminal:
`brew install git qemu gh` and `gh auth login`.

**On Linux:** your package manager has all three (`git qemu gh`), then
`gh auth login`.

Then get the launcher (once), in Git Bash / Terminal:

```
git clone https://github.com/dparksports/visor.git
cd visor
```

## Start the test drive

In Git Bash / Terminal, from the `visor` folder:

```
scripts/rig_session.sh up
```

The **first run** downloads the OS (watch the messages; give it a few
minutes). Then a **window opens and a desktop appears** — dark
background, a taskbar at the bottom with a blue **Start** button and a
clock. That window *is* visorOS running. Your mouse and keyboard work
inside it (click inside the window first so it captures them).

> First boot takes a minute or two. If you see black text scrolling or
> a brief blank screen, that's normal — wait for the taskbar.

## The tour — things to try (5 minutes)

**You don't need to memorize anything.** The first time the desktop
appears, a welcome card explains the one thing that matters: when the
taskbar shows **"Agents: N awaiting you" in amber, click it** — then
press the item's number and `y` to allow or `n` to deny. Everything
also lives in the **Start menu** (bottom-left).

Keyboard people: the shortcuts are **Windows key** (⊞) + a letter,
**after grabbing the keyboard** — click inside the window, then press
**Ctrl+Alt+G**. On Windows PCs the host eats ⊞-combos for its own
shortcuts (⊞+K is "Cast"), so the guest never sees them until you grab.
Ctrl+Alt+G again releases the keyboard when you want your PC back:

| Try this | What you get |
|---|---|
| Click **Start** (bottom-left), type `firefox` | The built-in browser opens. Note: web pages won't load — visorOS blocks all internet by default. That's the safety fence doing its job. |
| **⊞ + G** | The **Agent Center** — give an AI assistant a task. Pick one from the safe list (write a note, collect a system report, run a timer) and watch what happens: the assistant **asks your permission first** — an amber popup slides in and the taskbar lights up. |
| Approve the ask (click the amber taskbar item, press `y`) | The task runs and finishes. The note/report lands where the task said; the popup was the assistant knocking. |
| **⊞ + K** | The **review cards** — where the AI assistants ask your permission before doing anything risky. If you just approved a task, its story is here. Usually shows "no pending approvals": nobody is asking right now. |
| **⊞ + H** | The **Agent Hub** — a dashboard of the assistants: how many runs, what they were allowed to do, and a stop button. |
| **⊞ + T** | The **Timeline** — the activity log drawn as a story: what was asked, what was allowed, what happened. Green = approved, red = blocked. Your approved task is in here, with the decision you made on the record. |
| **⊞ + C** | The **consent view** — exactly what the last assistant was and wasn't allowed to do. |
| **⊞ + A** | The **agent store** — the list of installed assistant skills. |
| Click **Start** → any app | A normal desktop menu. Feel free to explore; you can't break anything. |

**The one-minute story this preview tells:** press **⊞ + G**, pick task 1
("write a welcome note"), press Enter. An amber popup appears — the
assistant asking. Click the amber taskbar item, press `y`. Go back to
the Agent Center: the task finished. Press **⊞ + T**: there's the whole
conversation — asked, approved, executed — in a log that can't be
quietly rewritten. That loop — *ask, decide, act, record* — is the
whole product.

## When you're done

Close the QEMU window, or — cleaner — open Git Bash / Terminal again
and run:

```
scripts/rig_session.sh down
```

Everything you did inside is discarded. Nothing stays on your computer
except the downloaded OS files in the `visor/build/session` folder
(delete the `visor` folder to remove every trace).

## If something looks wrong

| What you see | What to do |
|---|---|
| Black window with white text (a "login:" prompt) | The desktop hiccuped. Run `scripts/rig_session.sh down`, then `up` again. If it keeps happening, take a screenshot and report it. |
| "qemu not found" | QEMU isn't on PATH — reinstall it and tick *Add to PATH*, then open a NEW Git Bash window. |
| "gh failed" / "no green run found" | You're not logged in (`gh auth login`) or don't have access to the repo yet. |
| Download seems stuck | The OS is ~2 GB; slow connections take a while. Restart the command if it errors out — it resumes cleanly. |
| Everything is slow | The OS runs in software if your PC can't do hardware virtualization; still fine for a look around. |

## The fine print (the honest part)

- **Your computer is untouched.** The OS runs in a sealed bubble
  (a "virtual machine") in snapshot mode — close it and it's gone.
- **No spying, either direction.** visorOS phones nothing home, and its
  firewall blocks all outgoing internet by default. The browser inside
  won't load pages until an owner grants access — on purpose.
- **The AI assistants are caged.** They can't run commands, read files,
  or touch the network without a recorded decision, and you can watch
  every decision in the Timeline (⊞ + T).
- **This is a preview.** Some corners are unfinished (that's what a
  test drive is for). Notes and screenshots are welcome.
