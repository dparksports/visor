// visor-init — the boot-leg init. Marker contract v1 (see scripts/mkinitramfs.py).
//
// Static musl binary, zero crates. std is fine here: the musl target links its
// own static libc, so file reads and printing just work. mount/reboot are not
// exposed by std, so those go through raw x86_64 syscalls. stdout is the serial
// console (console=ttyS0), which is exactly what boot_test.py reads.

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
            0, // data — must be an explicit NULL in r8
        );
    }
}

fn power_off() -> ! {
    const RB_POWER_OFF: usize = 0x4321_fedc;
    const MAGIC1: usize = 0xfee1_dead;
    const MAGIC2: usize = 672_274_793;
    unsafe { syscall4(SYS_REBOOT, MAGIC1, MAGIC2, RB_POWER_OFF, 0) };
    // If power-off is refused, halt-spin: QEMU's -no-reboot still ends the run.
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

fn main() {
    mkdir("/proc");
    mkdir("/sys");
    mkdir("/dev");
    mount("proc", "/proc", "proc");
    mount("sysfs", "/sys", "sysfs");
    mount("dev", "/dev", "devtmpfs");

    let uptime = fs::read_to_string("/proc/uptime").unwrap_or_default();
    let up = uptime
        .split_whitespace()
        .next()
        .unwrap_or("0.00")
        .to_string();
    let mem = fs::read_to_string("/proc/meminfo").unwrap_or_default();
    let total = field_u64(&mem, "MemTotal:");
    let avail = field_u64(&mem, "MemAvailable:");

    println!("VISOR BOOT OK");
    println!("uptime={}", up);
    if let Some(t) = total {
        println!("mem_total_kb={}", t);
    }
    if let Some(a) = avail {
        println!("mem_available_kb={}", a);
    }
    println!("VISOR POWERING OFF");
    unsafe { syscall3(SYS_SYNC, 0, 0, 0) };
    power_off();
}
