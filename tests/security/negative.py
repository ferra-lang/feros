#!/usr/bin/env python3
"""Auth/permission negative tests (Group 5).

Host Ferra harness assembled from the verbatim logic under test
(setuid_allowed/auth_pack, kern_kill/kern_signal, fs_perm_ok,
vfs_sticky_ok, vfs_chmod_chown, setup validators) with arena
stubs for state pages. Every check is a denial that must hold
(plus the matching allow, so a deny-everything regression also
fails). See docs/SECURITY.md for the review these came from.
"""
import os, re, subprocess, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from fuzz import extract_fn, read, consts, FERRA, ROOT

STUBS = r"""
fn read_u8_at(a: usize) -> u8 { unsafe { (a as *const u8).read() } }
fn write_u8_at(a: usize, v: u8) { unsafe { (a as *mut u8).write(v); } }
fn read_u16_at(a: usize) -> u16 { unsafe { (a as *const u16).read() } }
fn write_u16_at(a: usize, v: u16) { unsafe { (a as *mut u16).write(v); } }
fn read_u64_at(a: usize) -> u64 { unsafe { (a as *const u64).read() } }
fn write_u64_at(a: usize, v: u64) { unsafe { (a as *mut u64).write(v); } }
fn read_usize_at(a: usize) -> usize { unsafe { (a as *const usize).read() } }
fn write_usize_at(a: usize, v: usize) { unsafe { (a as *mut usize).write(v); } }
fn st_get(base: usize, idx: usize) -> usize { read_usize_at(base + idx * 8) }
fn st_set(base: usize, idx: usize, v: usize) { write_usize_at(base + idx * 8, v); }
fn ta_get(sched: usize, base: usize, id: usize) -> usize { st_get(sched, base + id) }
fn ta_set(sched: usize, base: usize, id: usize, v: usize) { st_set(sched, base + id, v); }
fn task_word(id: usize, field: usize) -> usize { 64usize + id * 16usize + field }
fn cur_uid(sched: usize) -> usize {
    ta_get(sched, TA_UID, st_get(sched, ST_CURRENT))
}
fn serial_write(s: &str) { }
fn serial_write_dec(v: u64) { }
fn peek(p: usize, i: usize) -> u8 { read_u8_at(p + i) }
fn buf_len(p: usize) -> usize {
    let mut n: usize = 0;
    while n < 256 && read_u8_at(p + n) != 0u8 { n += 1; }
    n
}
fn buf_eq_str(p: usize, len: usize, s: &str) -> bool {
    if len != s.len() as usize { return false; }
    let mut i: usize = 0;
    while i < len {
        if read_u8_at(p + i) != s[i as i32] as u8 { return false; }
        i += 1;
    }
    true
}
// FerFS inode stub: inode table lives at fs + ino*64 in the arena.
fn fs_inode_read(fs: usize, ino: usize, buf: usize) -> bool {
    if ino >= 120 { return false; }
    let mut i: usize = 0;
    while i < 64 {
        write_u8_at(buf + i, read_u8_at(fs + ino * 64 + i));
        i += 1;
    }
    true
}
// VFS stubs for vfs_chmod_chown: resolve to inode 1, record set_meta.
fn vfs_resolve_inode(vfs: usize, kpath: usize, klen: usize) -> i64 { 1 }
fn vfs_fs_of_mount(vfs: usize) -> usize { st_get(vfs, 0) }
fn fs_set_meta(fs: usize, ino: usize, uid: usize, gid: usize, mode: usize) -> bool {
    st_set(fs, 200usize, uid);
    st_set(fs, 201usize, gid);
    st_set(fs, 202usize, mode);
    true
}
"""

MAIN = r"""
fn check(name: &str, cond: bool, fails: &mut usize) {
    if cond {
        println!("PASS {}", name);
    } else {
        println!("FAIL {}", name);
        *fails += 1;
    }
}

fn put_str(base: usize, s: &str) {
    let mut i: usize = 0;
    while i < s.len() as usize {
        write_u8_at(base + i, s[i as i32] as u8);
        i += 1;
    }
    write_u8_at(base + i, 0u8);
}

fn set_inode(fs: usize, ino: usize, uid: usize, gid: usize, mode: usize) {
    write_u16_at(fs + ino * 64 + INO_UID, uid as u16);
    write_u16_at(fs + ino * 64 + INO_GID, gid as u16);
    write_u16_at(fs + ino * 64 + INO_MODE16, mode as u16);
}

fn main() {
    let mut fails: usize = 0;
    let mut arena: [u64; 8192] = ARENA_INIT;
    let base: usize = unsafe { (&raw const arena[8191]) as usize };
    let sched = base;
    let fs = base + 16384usize;
    let vfs = base + 32768usize;
    let buf = base + 40960usize;

    // ---- SYS_SETUID / TA_AUTH binding ----
    let auth = auth_pack(1000, 1000);
    check("setuid_root_any", setuid_allowed(0, 0, 1000, 1000), &mut fails);
    check("setuid_no_auth_denied", !setuid_allowed(1000, 0, 1000, 1000), &mut fails);
    check("setuid_exact_auth_allowed", setuid_allowed(1000, auth, 1000, 1000), &mut fails);
    check("setuid_gid_root_denied", !setuid_allowed(1000, auth, 1000, 0), &mut fails);
    check("setuid_uid_root_denied", !setuid_allowed(1000, auth, 0, 1000), &mut fails);
    check("setuid_other_uid_denied", !setuid_allowed(1000, auth, 1001, 1000), &mut fails);
    check("auth_uid_roundtrip", auth_uid(auth) == 1000, &mut fails);
    check("auth_uid_none", auth_uid(0) == 18446744073709551615usize, &mut fails);

    // ---- SYS_KILL ----
    // task 1 = caller uid 1000, task 2 = uid 1001, task 3 = uid 1000
    st_set(sched, ST_CURRENT, 1);
    ta_set(sched, TA_UID, 1, 1000);
    ta_set(sched, TA_UID, 2, 1001);
    ta_set(sched, TA_UID, 3, 1000);
    st_set(sched, task_word(2, TASK_STATE), TASK_READY);
    st_set(sched, task_word(3, TASK_STATE), TASK_READY);
    check("kill_other_uid_denied", kern_kill(sched, 2, 9) == ERR_PERM, &mut fails);
    check("kill_other_uid_still_ready",
          st_get(sched, task_word(2, TASK_STATE)) == TASK_READY, &mut fails);
    check("kill_task0_denied", kern_kill(sched, 0, 9) == ERR_EINVAL, &mut fails);
    check("kill_self_denied", kern_kill(sched, 1, 9) == ERR_EINVAL, &mut fails);
    check("kill_bad_task_denied", kern_kill(sched, 999, 9) == ERR_EINVAL, &mut fails);
    check("kill_bad_sig_denied", kern_kill(sched, 3, 7) == ERR_EINVAL, &mut fails);
    check("kill_same_uid_allowed", kern_kill(sched, 3, 9) == 0, &mut fails);
    check("kill_finished_denied", kern_kill(sched, 3, 9) == ERR_NOENT, &mut fails);
    ta_set(sched, TA_UID, 1, 0);
    check("kill_root_allowed", kern_kill(sched, 2, 15) == 0, &mut fails);

    // ---- fs_perm_ok ----
    set_inode(fs, 1, 1000, 1000, 384); // 0600
    check("perm_owner_rw", fs_perm_ok(fs, 1, 1000, 1000, 6), &mut fails);
    check("perm_owner_no_x", !fs_perm_ok(fs, 1, 1000, 1000, 1), &mut fails);
    check("perm_group_denied_0600", !fs_perm_ok(fs, 1, 1001, 1000, 4), &mut fails);
    check("perm_other_denied_0600", !fs_perm_ok(fs, 1, 1001, 1001, 4), &mut fails);
    check("perm_root_bypass", fs_perm_ok(fs, 1, 0, 0, 7), &mut fails);
    set_inode(fs, 1, 1000, 1000, 420); // 0644
    check("perm_other_read_0644", fs_perm_ok(fs, 1, 1001, 1001, 4), &mut fails);
    check("perm_other_write_denied_0644", !fs_perm_ok(fs, 1, 1001, 1001, 2), &mut fails);
    set_inode(fs, 1, 1000, 1000, 0); // legacy mode 0 = 0777
    check("perm_legacy_0777", fs_perm_ok(fs, 1, 1001, 1001, 7), &mut fails);
    check("perm_bad_inode_denied", !fs_perm_ok(fs, 999, 1000, 1000, 4), &mut fails);

    // ---- sticky /tmp ----
    st_set(vfs, 0, fs);
    set_inode(fs, 2, 0, 0, 1023); // 01777 dir owned by root
    set_inode(fs, 3, 1001, 1001, 420);
    st_set(vfs, VFS_CUR_UID, 1000);
    check("sticky_other_file_denied", !vfs_sticky_ok(vfs, fs, 2, 3), &mut fails);
    st_set(vfs, VFS_CUR_UID, 1001);
    check("sticky_own_file_allowed", vfs_sticky_ok(vfs, fs, 2, 3), &mut fails);
    st_set(vfs, VFS_CUR_UID, 0);
    check("sticky_root_allowed", vfs_sticky_ok(vfs, fs, 2, 3), &mut fails);
    set_inode(fs, 2, 0, 0, 511); // 0777, no sticky
    st_set(vfs, VFS_CUR_UID, 1000);
    check("nonsticky_allowed", vfs_sticky_ok(vfs, fs, 2, 3), &mut fails);

    // ---- chmod/chown ----
    set_inode(fs, 1, 1000, 1000, 420);
    st_set(vfs, VFS_CUR_UID, 1001);
    check("chmod_nonowner_denied",
          vfs_chmod_chown(vfs, buf, 1, 384, 65536, 0) == ERR_PERM, &mut fails);
    check("chown_nonroot_denied",
          vfs_chmod_chown(vfs, buf, 1, 65536, 1001, 1001) == ERR_PERM, &mut fails);
    st_set(vfs, VFS_CUR_UID, 1000);
    check("chmod_owner_allowed",
          vfs_chmod_chown(vfs, buf, 1, 384, 65536, 0) == 0, &mut fails);
    check("chown_owner_nonroot_denied",
          vfs_chmod_chown(vfs, buf, 1, 65536, 0, 0) == ERR_PERM, &mut fails);
    st_set(vfs, VFS_CUR_UID, 0);
    check("chown_root_allowed",
          vfs_chmod_chown(vfs, buf, 1, 65536, 1001, 1001) == 0, &mut fails);

    // ---- setup validators ----
    put_str(buf, "root");
    check("setup_username_root_denied", !su_valid_username(buf), &mut fails);
    put_str(buf, "www");
    check("setup_username_www_denied", !su_valid_username(buf), &mut fails);
    put_str(buf, "a:b");
    check("setup_username_colon_denied", !su_valid_username(buf), &mut fails);
    put_str(buf, "9abc");
    check("setup_username_digit_first_denied", !su_valid_username(buf), &mut fails);
    put_str(buf, "");
    check("setup_username_empty_denied", !su_valid_username(buf), &mut fails);
    put_str(buf, "dat-1_x");
    check("setup_username_ok", su_valid_username(buf), &mut fails);
    put_str(buf, "-host");
    check("setup_hostname_dash_denied", !su_valid_hostname(buf), &mut fails);
    put_str(buf, "feros-1");
    check("setup_hostname_ok", su_valid_hostname(buf), &mut fails);
    put_str(buf, "short");
    check("setup_password_short_denied", !su_valid_password(buf), &mut fails);
    put_str(buf, "has space pw");
    check("setup_password_space_denied", !su_valid_password(buf), &mut fails);
    put_str(buf, "correct-horse");
    check("setup_password_ok", su_valid_password(buf), &mut fails);

    if fails == 0 {
        println!("NEGATIVE OK");
    } else {
        println!("NEGATIVE FAILURES {}", fails);
    }
}
"""

def build():
    auth = read("kernel/src/auth.fer")
    ipc = read("kernel/src/ipc.fer")
    ferfs = read("fs/ferfs/src/ferfs.fer")
    vfs = read("fs/vfs/src/vfs.fer")
    setup = read("user/setup/src/setup-core.fer")
    included = "\n".join([
        "\n".join(extract_fn(auth, f) for f in
                  ("auth_pack", "auth_uid", "setuid_allowed")),
        "\n".join(extract_fn(ipc, f) for f in ("kern_kill", "kern_signal")),
        "\n".join(extract_fn(ferfs, f) for f in
                  ("fs_inode_meta", "fs_perm_ok")),
        "\n".join(extract_fn(vfs, f) for f in
                  ("vfs_chmod_chown", "vfs_sticky_ok")),
        "\n".join(extract_fn(setup, f) for f in
                  ("su_valid_username", "su_valid_hostname",
                   "su_valid_password")),
    ])
    ctext, _ = consts()
    defined = set(re.findall(r"^const ([A-Z][A-Z0-9_]*)", included, re.M))
    keep = [ln for ln in ctext.splitlines()
            if re.match(r"const ([A-Z][A-Z0-9_]*)", ln).group(1) not in defined]
    main = MAIN.replace("ARENA_INIT", "[" + ",".join(["0u64"] * 8192) + "]")
    return "\n".join(["// GENERATED by tests/security/negative.py",
                      "\n".join(keep), STUBS, included, main])

def main():
    outdir = os.path.join(ROOT, "build", "security")
    os.makedirs(outdir, exist_ok=True)
    srcpath = os.path.join(outdir, "negative-harness.fer")
    with open(srcpath, "w") as f:
        f.write(build())
    r = subprocess.run([FERRA, "build", srcpath], capture_output=True, text=True)
    if r.returncode != 0:
        print("negative harness build failed:\n", r.stdout[-2000:], r.stderr[-2000:])
        return 1
    r = subprocess.run([os.path.join(outdir, "negative-harness")],
                       capture_output=True, text=True, timeout=60)
    sys.stdout.write(r.stdout)
    if r.returncode != 0 or "NEGATIVE OK" not in r.stdout:
        print(f"NEGATIVE TESTS FAILED exit={r.returncode} {r.stderr[-500:]}")
        return 1
    return 0

if __name__ == "__main__":
    sys.exit(main())
