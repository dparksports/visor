// visor-init — the boot-leg init. Marker contract v1 + G1 hardening block v1.1
// (see SPEC-BOOT.md). Zero crates; std over static musl; mount/reboot via raw
// x86_64 syscalls. stdout is the serial console read by boot_test.py.
//
// G1 PARITY RULE: the busybox-sh fallback (scripts/mkinitramfs.py INIT_SH)
// implements the same checks and must print a byte-identical G1 block for the
// same kernel/cmdline. gate_g1.py enforces this — two implementations, one
// contract, the harnessOS oracle pattern.

use core::arch::asm;
use std::fs;

#[inline]
unsafe fn syscall3(n: usize, a: usize, b: usize, c: usize) -> isize {
    let ret: isize;
    unsafe {
        asm!(
            "syscall",
            inlateout("rax") n => ret,
            in("rdi") a, in("rsi") b, in("rdx") c,
            lateout("rcx") _, lateout("r11") _,
            options(nostack)
        );
    }
    ret
}

#[inline]
unsafe fn syscall4(n: usize, a: usize, b: usize, c: usize, d: usize) -> isize {
    let ret: isize;
    unsafe {
        asm!(
            "syscall",
            inlateout("rax") n => ret,
            in("rdi") a, in("rsi") b, in("rdx") c, in("r10") d,
            lateout("rcx") _, lateout("r11") _,
            options(nostack)
        );
    }
    ret
}

#[inline]
unsafe fn syscall5(n: usize, a: usize, b: usize, c: usize, d: usize, e: usize) -> isize {
    let ret: isize;
    unsafe {
        asm!(
            "syscall",
            inlateout("rax") n => ret,
            in("rdi") a, in("rsi") b, in("rdx") c, in("r10") d, in("r8") e,
            lateout("rcx") _, lateout("r11") _,
            options(nostack)
        );
    }
    ret
}

const SYS_MKDIR: usize = 83;
const SYS_MOUNT: usize = 165;
const SYS_SYNC: usize = 162;
const SYS_REBOOT: usize = 169;

fn mkdir(path: &str) {
    let c = std::ffi::CString::new(path).unwrap();
    unsafe { syscall3(SYS_MKDIR, c.as_ptr() as usize, 0o755, 0) };
}

fn mount(src: &str, target: &str, fstype: &str) {
    let s = std::ffi::CString::new(src).unwrap();
    let t = std::ffi::CString::new(target).unwrap();
    let f = std::ffi::CString::new(fstype).unwrap();
    unsafe {
        syscall5(
            SYS_MOUNT,
            s.as_ptr() as usize,
            t.as_ptr() as usize,
            f.as_ptr() as usize,
            0, // mountflags
            0, // data — explicit NULL in r8
        );
    }
}

fn power_off() -> ! {
    const RB_POWER_OFF: usize = 0x4321_fedc;
    const MAGIC1: usize = 0xfee1_dead;
    const MAGIC2: usize = 672_274_793;
    unsafe { syscall4(SYS_REBOOT, MAGIC1, MAGIC2, RB_POWER_OFF, 0) };
    loop {
        unsafe { asm!("hlt", options(nostack)) };
    }
}

fn field_u64(text: &str, key: &str) -> Option<u64> {
    text.lines()
        .find(|l| l.starts_with(key))
        .and_then(|l| l[key.len()..].split_whitespace().next())
        .and_then(|w| w.parse().ok())
}

// ---- G1 hardening block ----------------------------------------------------
//
// Marker grammar (SPEC-BOOT v1.1), exact lines, canonical order:
//   VISOR G1 BEGIN
//   cmdline_lockdown ok|missing
//   lockdown=<bracketed> ok|fail
//   sysctl.<name>=<want> ok|fail|absent     (absent allowed only if optional)
//   modules_disabled=1 locked|fail|absent
//   net.routes=<n> ok|fail                  (fail iff n != 0)
//   net.listeners=<n> ok|fail               (fail iff n != 0)
//   VISOR G1 HARDENING PASS|FAIL
//
// Ratchet semantics: a numeric sysctl already at-or-above the target is `ok`
// without writing — hardening never loosens.

struct NumSpec {
    path: &'static str,
    name: &'static str,
    want: i64,
    at_least: bool,  // ge compare (e.g. perf_event_paranoid: higher = stricter)
    optional: bool,  // kernel may legitimately lack the knob
}

const SYSCTL_SET: &[NumSpec] = &[
    NumSpec { path: "/proc/sys/kernel/kptr_restrict", name: "kptr_restrict", want: 2, at_least: false, optional: false },
    NumSpec { path: "/proc/sys/kernel/dmesg_restrict", name: "dmesg_restrict", want: 1, at_least: false, optional: false },
    NumSpec { path: "/proc/sys/kernel/perf_event_paranoid", name: "perf_event_paranoid", want: 3, at_least: true, optional: false },
    NumSpec { path: "/proc/sys/kernel/unprivileged_bpf_disabled", name: "unprivileged_bpf_disabled", want: 1, at_least: false, optional: false },
    NumSpec { path: "/proc/sys/kernel/unprivileged_userns_clone", name: "unprivileged_userns_clone", want: 0, at_least: false, optional: true }, // Debian patch
    NumSpec { path: "/proc/sys/user/max_user_namespaces", name: "max_user_namespaces", want: 0, at_least: false, optional: false },
    NumSpec { path: "/proc/sys/kernel/kexec_load_disabled", name: "kexec_load_disabled", want: 1, at_least: false, optional: true },
    NumSpec { path: "/proc/sys/kernel/randomize_va_space", name: "randomize_va_space", want: 2, at_least: false, optional: false },
    NumSpec { path: "/proc/sys/fs/suid_dumpable", name: "suid_dumpable", want: 0, at_least: false, optional: false },
];

fn read_trim(path: &str) -> Option<String> {
    fs::read_to_string(path).ok().map(|s| s.trim().to_string())
}

fn num_ok(cur: i64, want: i64, at_least: bool) -> bool {
    if at_least { cur >= want } else { cur == want }
}

fn g1_block() -> bool {
    let mut fail = false;
    println!("VISOR G1 BEGIN");
    println!("kernel={}",
             read_trim("/proc/sys/kernel/osrelease").unwrap_or_default());

    // 1. cmdline presence (diagnostic: distinguishes "param not passed" from
    //    "kernel ignored it")
    let cmdline = read_trim("/proc/cmdline").unwrap_or_default();
    let cl_ok = cmdline.contains("lockdown=confidentiality");
    println!("cmdline_lockdown {}", if cl_ok { "ok" } else { "missing" });
    if !cl_ok {
        fail = true;
    }

    // 2. lockdown LSM state (requires securityfs)
    mkdir("/sys/kernel/security");
    mount("none", "/sys/kernel/security", "securityfs");
    let ld = read_trim("/sys/kernel/security/lockdown")
        .and_then(|s| {
            let a = s.find('[')?;
            let b = s[a + 1..].find(']')? + a + 1;
            Some(s[a + 1..b].to_string())
        })
        .unwrap_or_default();
    let ld_ok = ld == "confidentiality";
    println!("lockdown={} {}", if ld.is_empty() { "none" } else { &ld }, if ld_ok { "ok" } else { "fail" });
    if !ld_ok {
        fail = true;
    }

    // 3. numeric sysctls, ratchet-only
    for sp in SYSCTL_SET {
        match read_trim(sp.path).and_then(|s| s.parse::<i64>().ok()) {
            None => {
                if sp.optional {
                    println!("sysctl.{} absent", sp.name);
                } else {
                    println!("sysctl.{}={} fail", sp.name, sp.want);
                    fail = true;
                }
            }
            Some(cur) if num_ok(cur, sp.want, sp.at_least) => {
                println!("sysctl.{}={} ok", sp.name, sp.want);
            }
            Some(_) => {
                let _ = fs::write(sp.path, sp.want.to_string());
                match read_trim(sp.path).and_then(|s| s.parse::<i64>().ok()) {
                    Some(now) if num_ok(now, sp.want, sp.at_least) => {
                        println!("sysctl.{}={} ok", sp.name, sp.want);
                    }
                    _ => {
                        println!("sysctl.{}={} fail", sp.name, sp.want);
                        fail = true;
                    }
                }
            }
        }
    }

    // 4. core_pattern: string knob, overwrite (dumps are the broker's job)
    let cp_want = "|/bin/false";
    let cp_ok = match read_trim("/proc/sys/kernel/core_pattern") {
        Some(cur) if cur == cp_want => true,
        _ => {
            let _ = fs::write("/proc/sys/kernel/core_pattern", cp_want);
            read_trim("/proc/sys/kernel/core_pattern").map(|s| s == cp_want).unwrap_or(false)
        }
    };
    println!("sysctl.core_pattern={} {}", cp_want, if cp_ok { "ok" } else { "fail" });
    if !cp_ok {
        fail = true;
    }

    // 5. modules_disabled: one-way door — write 1, verify, verify 0 is refused
    let md_path = "/proc/sys/kernel/modules_disabled";
    let md = if read_trim(md_path).is_none() {
        println!("modules_disabled absent");
        true // no module support at all is strictly stronger
    } else {
        let _ = fs::write(md_path, "1");
        let locked = read_trim(md_path).as_deref() == Some("1")
            && fs::write(md_path, "0").is_err();
        println!("modules_disabled=1 {}", if locked { "locked" } else { "fail" });
        locked
    };
    if !md {
        fail = true;
    }

    // 6. network posture: no routes, no listeners (default-deny by absence;
    //    nftables enforcement lands with the appliance image at G2/G3)
    let routes = fs::read_to_string("/proc/net/route")
        .map(|s| s.lines().filter(|l| !l.is_empty() && !l.starts_with("Iface")).count())
        .unwrap_or(usize::MAX);
    println!("net.routes={} {}", routes, if routes == 0 { "ok" } else { "fail" });
    if routes != 0 {
        fail = true;
    }
    let listeners = ["/proc/net/tcp", "/proc/net/tcp6"]
        .iter()
        .map(|p| {
            fs::read_to_string(p)
                // header line is "  sl: ..." — leading spaces, so trim first
                .map(|s| s.lines().filter(|l| !l.trim().is_empty() && !l.trim_start().starts_with("sl")).count())
                .unwrap_or(usize::MAX)
        })
        .sum::<usize>();
    println!("net.listeners={} {}", listeners, if listeners == 0 { "ok" } else { "fail" });
    if listeners != 0 {
        fail = true;
    }

    println!("VISOR G1 HARDENING {}", if fail { "FAIL" } else { "PASS" });
    !fail
}

fn main() {
    mkdir("/proc");
    mkdir("/sys");
    mkdir("/dev");
    mkdir("/sys/kernel");
    mkdir("/sys/kernel/security");
    mount("proc", "/proc", "proc");
    mount("sysfs", "/sys", "sysfs");
    mount("dev", "/dev", "devtmpfs");
    mount("none", "/sys/kernel/security", "securityfs");

    let uptime = fs::read_to_string("/proc/uptime").unwrap_or_default();
    let up = uptime.split_whitespace().next().unwrap_or("0.00").to_string();
    let mem = fs::read_to_string("/proc/meminfo").unwrap_or_default();

    // v1 markers first — unchanged, the contract is additive
    println!("VISOR BOOT OK");
    println!("uptime={}", up);
    if let Some(t) = field_u64(&mem, "MemTotal:") {
        println!("mem_total_kb={}", t);
    }
    if let Some(a) = field_u64(&mem, "MemAvailable:") {
        println!("mem_available_kb={}", a);
    }

    g1_block();

    println!("VISOR POWERING OFF");
    unsafe { syscall3(SYS_SYNC, 0, 0, 0) };
    power_off();
}
