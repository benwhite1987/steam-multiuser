#!/usr/bin/python3 -IB
"""Opt-in, reversible pilot for an Arch v1 default installation. Not packaged."""

import argparse
import fcntl
import gzip
import hashlib
import json
import os
import pwd
import stat
import subprocess
import tempfile
from pathlib import Path

PAM = Path("/etc/pam.d/system-login")
HOOK = b"session optional pam_exec.so stdout /usr/local/bin/steam-session-mount.sh\n"
HELPERS = [
    Path("/usr/local/bin") / filename
    for filename in ("steam-session-mount.sh", "steam-compatdata-mount.sh", "steam-multiuser.sh")
]
TARGET = Path("/steam-library/steamapps/compatdata")
STATE = Path("/var/lib/steam-multiuser")
CONFIG = Path("/etc/steam-multiuser.conf")


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def packaged_login():
    tables = list(Path("/var/lib/pacman/local").glob("pambase-*/mtree"))
    require(len(tables) == 1, "Expected one installed pambase package")
    with gzip.open(tables[0], "rt") as stream:
        for line in stream:
            if line.startswith("./etc/pam.d/system-login "):
                return next(word[13:] for word in line.split() if word.startswith("sha256digest="))
    raise ValueError("No packaged system-login checksum")


def stripped(original):
    require(original.splitlines(keepends=True).count(HOOK) == 1, "Expected one exact v1 hook")
    updated = original.replace(HOOK, b"")
    require(
        hashlib.sha256(updated).hexdigest() == packaged_login(),
        "Other PAM changes present; refusing transition",
    )
    return updated


def identity(path):
    info = path.lstat()
    require(
        stat.S_ISDIR(info.st_mode) and path.resolve(strict=True) == path,
        f"Not a real directory: {path}",
    )
    return [info.st_dev, info.st_ino, info.st_uid]


def mount_count():
    entries = [line.split()[4] for line in Path("/proc/self/mountinfo").read_text().splitlines()]
    require(not any(path.startswith(str(TARGET) + "/") for path in entries), "Child mounts present")
    return entries.count(str(TARGET))


def offline():
    for comm in Path("/proc").glob("[0-9]*/comm"):
        try:
            name = comm.read_bytes().strip()
        except (FileNotFoundError, ProcessLookupError):
            continue
        require(name not in (b"steam", b"steamwebhelper"), "Close Steam on all accounts")


def check_file(path):
    st = path.lstat()
    require(
        stat.S_ISREG(st.st_mode)
        and st.st_nlink == 1
        and st.st_uid == st.st_gid == 0
        and not st.st_mode & 0o022,
        f"Unexpected file ownership or permissions: {path}",
    )


def check_underlying():
    require(mount_count() == 0, "A mount remains")
    require(
        identity(TARGET)[2] == 0
        and TARGET.stat().st_gid == 0
        and TARGET.stat().st_mode & 0o777 == 0
        and not any(TARGET.iterdir()),
        "Underlying compatdata is not empty root:root 000",
    )


def probe():
    """Inspect behind the bind in a throwaway namespace before touching PAM."""
    pid = os.fork()
    if pid == 0:
        try:
            os.unshare(os.CLONE_NEWNS)
            require(
                not os.path.samefile("/proc/self/ns/mnt", "/proc/1/ns/mnt"),
                "Unable to create a private probe namespace",
            )
            subprocess.run(["/usr/bin/mount", "--make-rprivate", "/"], check=True)
            subprocess.run(["/usr/bin/umount", "--internal-only", str(TARGET)], check=True)
            check_underlying()
        except BaseException as exc:
            print(f"Probe failed: {exc}", flush=True)
            os._exit(1)
        os._exit(0)
    require(os.waitpid(pid, 0)[1] == 0, "Private probe failed; host unchanged")


def sync(path):
    fd = os.open(path, os.O_DIRECTORY | os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def write(path, contents, mode=0o600):
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as stream:
        tmp = Path(stream.name)
        try:
            stream.write(contents)
            stream.flush()
            os.fchmod(stream.fileno(), mode)
            os.fsync(stream.fileno())
            os.replace(tmp, path)
        finally:
            tmp.unlink(missing_ok=True)
    sync(path.parent)
    require(path.read_bytes() == contents, f"Verification failed for {path}")


def restore(folder):
    require(
        folder.parent == STATE
        and folder.name.startswith("pilot-")
        and identity(folder)[2] == 0
        and not folder.stat().st_mode & 0o077,
        "Use the saved root-owned recovery copy",
    )
    original = (folder / PAM.name).read_bytes()
    updated = stripped(original)
    info = json.loads((folder / "mount.json").read_text())
    source = Path(info["source"])
    require(PAM.read_bytes() in (original, updated), "PAM changed since pilot")
    require(identity(source) == info["identity"], "Source identity changed")
    for path in HELPERS:
        require(path.read_bytes() == (folder / path.name).read_bytes(), f"Changed helper: {path}")
    if mount_count() == 0:
        require(identity(TARGET)[2] == 0, "Unexpected target owner; review before remount")
        subprocess.run(["/usr/bin/mount", "--bind", str(source), str(TARGET)], check=True)
    require(mount_count() == 1 and TARGET.samefile(source), "Unexpected mount; review manually")
    if PAM.read_bytes() == updated:
        write(PAM, original, 0o644)
    print("Original Steam mount and PAM file restored.")


def transition(apply):
    original = PAM.read_bytes()
    updated = stripped(original)
    require(not CONFIG.exists(), "Only default v1 installations supported")
    require(mount_count() == 1, "Expected a single existing compatibility bind")
    device = identity(TARGET)
    require(device[2] > 0, "Expected a user's mounted prefixes")
    home = Path(pwd.getpwuid(device[2]).pw_dir)
    source = home / ".local/share/Steam/steamapps/compatdata"
    require(identity(source) == device, "Unexpected prefix source")
    require(identity(TARGET.parent)[2] == 0, "Unexpected steamapps ownership")
    for path in HELPERS:
        check_file(path)
    print(f"Verified packaged PAM baseline and one mount from {source}", flush=True)
    if not apply:
        return
    probe()
    folder = Path(tempfile.mkdtemp(prefix="pilot-", dir=STATE))
    for path in HELPERS:
        write(folder / path.name, path.read_bytes())
    write(folder / PAM.name, original)
    write(folder / "mount.json", json.dumps({"source": str(source), "identity": device}).encode())
    write(folder / "legacy-pilot.py", Path(__file__).read_bytes(), 0o700)
    sync(STATE)
    print(f"Rollback: sudo /usr/bin/python3 -IB {folder}/legacy-pilot.py --restore", flush=True)
    offline()
    require(
        PAM.read_bytes() == original and mount_count() == 1 and TARGET.samefile(source),
        "Preflight state changed",
    )
    try:
        write(PAM, updated, 0o644)
        offline()
        subprocess.run(["/usr/bin/umount", "--internal-only", str(TARGET)], check=True)
        check_underlying()
        require(identity(source) == device, "Prefix source changed")
    except BaseException:
        restore(folder)
        raise
    print("Pilot active: packaged PAM file, no global bind, empty locked target.")


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    mode = cli.add_mutually_exclusive_group(required=True)
    mode.add_argument("--preview", action="store_true")
    mode.add_argument("--apply", action="store_true")
    mode.add_argument("--restore", action="store_true")
    args = cli.parse_args()
    check_file(PAM)
    require(
        stat.S_IMODE(PAM.stat().st_mode) == 0o644 and not os.listxattr(PAM),
        "Unexpected PAM mode or extended attributes",
    )
    offline()
    if args.preview:
        return transition(False)
    require(os.geteuid() == 0, "Administrator approval required")
    require(os.path.samefile("/proc/self/ns/mnt", "/proc/1/ns/mnt"), "Not in host namespace")
    require(identity(STATE)[2] == 0 and not STATE.stat().st_mode & 0o077, "Unsafe state directory")
    os.umask(0o077)
    with open("/run/steam-multiuser.lock", "a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        if args.restore:
            restore(Path(__file__).resolve().parent)
        else:
            require(
                Path("/usr/local/bin/steam-multiuser-v2").is_file(), "Install v2 alongside v1 first"
            )
            transition(True)


if __name__ == "__main__":
    main()
