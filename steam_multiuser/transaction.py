"""Offline maintenance: exclusive lock, durable undo records and bounded file operations."""

import base64
import fcntl
import hashlib
import json
import os
import re
import secrets
import stat
import subprocess
import tempfile
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path

from . import ui
from .config import account
from .metadata import read_regular
from .permissions import ACCESS, DEFAULT, xattr

STATE = Path("/var/lib/steam-multiuser")


@contextmanager
def as_user(user):
    """Perform only local file operations under the account's normal permissions."""
    if user is None or user.pw_uid == os.geteuid():
        yield
        return
    groups, gid = os.getgroups(), os.getegid()
    try:
        os.initgroups(user.pw_name, user.pw_gid)
        os.setresgid(user.pw_gid, user.pw_gid, 0)
        os.setresuid(user.pw_uid, user.pw_uid, 0)
        yield
    finally:
        os.setresuid(0, 0, 0)
        os.setresgid(gid, gid, gid)
        os.setgroups(groups)


def offline():
    for path in Path("/proc").glob("[0-9]*/comm"):
        try:
            name = path.read_text(errors="replace").strip()
        except ProcessLookupError:
            continue
        except FileNotFoundError:
            continue
        if name in {"steam", "steamwebhelper"}:
            raise ValueError("Exit Steam on all accounts before maintenance")


@contextmanager
def locked(*, code_only=False):
    fd = os.open("/run/steam-multiuser.lock", os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise ValueError("Another maintenance operation is active") from None
        if not code_only:
            offline()
        yield
    finally:
        os.close(fd)


@contextmanager
def pinned(path):
    """Do not follow links anywhere in a privileged permission change."""
    fd = os.open("/", os.O_DIRECTORY | os.O_RDONLY)
    try:
        if not path.is_absolute() or not path.name or ".." in path.parts:
            raise ValueError(f"Unsafe path: {path}")
        for i, name in enumerate(path.parts[1:], 1):
            flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
            if i < len(path.parts) - 1:
                flags |= os.O_DIRECTORY
            child = os.open(name, flags, dir_fd=fd)
            os.close(fd)
            fd = child
        st = os.fstat(fd)
        if not stat.S_ISDIR(st.st_mode) and not (stat.S_ISREG(st.st_mode) and st.st_nlink == 1):
            raise ValueError(f"Refusing special or multiply-linked file: {path}")
        yield fd
    finally:
        os.close(fd)


def acl_state(fd):
    st = os.fstat(fd)
    attrs = {}
    for name in (ACCESS, DEFAULT):
        raw = xattr(fd, name)
        attrs[name] = raw.hex() if raw is not None else None
    return dict(
        device=st.st_dev,
        inode=st.st_ino,
        mode=stat.S_IMODE(st.st_mode),
        gid=st.st_gid,
        uid=st.st_uid,
        attrs=attrs,
    )


def restore_acl(fd, data, preview):
    current = acl_state(fd)
    if any(current[k] != data[k] for k in ("device", "inode", "uid")):
        raise ValueError("File identity changed; refusing to apply old permissions")
    if preview:
        return
    os.fchown(fd, -1, data["gid"])
    os.fchmod(fd, data["mode"])
    for name, raw in data["attrs"].items():
        if raw is not None:
            os.setxattr(fd, name, bytes.fromhex(raw))
        elif xattr(fd, name) is not None:
            os.removexattr(fd, name)


def atomic(path, content, mode, expected):
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as f:
        tmp = Path(f.name)
        try:
            f.write(content)
            f.flush()
            os.fchmod(f.fileno(), mode & 0o777)
            os.fsync(f.fileno())
            if expected is None:
                os.link(tmp, path)
            else:
                if read_regular(path) != expected:
                    raise ValueError(f"Concurrent change to {path}; stopping")
                os.replace(tmp, path)
        finally:
            tmp.unlink(missing_ok=True)
    sync_directory(path.parent)


def sync_directory(path):
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


class Transaction:
    def __init__(self, preview=False):
        self.preview = preview
        self.id = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ-") + secrets.token_hex(4)
        self.log = STATE / (self.id + ".jsonl")

    def record(self, event, **data):
        if self.preview:
            return
        if not self.log.exists():
            STATE.mkdir(mode=0o700, parents=True, exist_ok=True)
            info = STATE.lstat()
            if not stat.S_ISDIR(info.st_mode) or info.st_uid or info.st_mode & 0o077:
                raise ValueError(f"Unsafe journal directory: {STATE}")
            ui.fix(f"Recovery journal: {self.id}", flush=True)
        with self.log.open("a", encoding="utf-8") as f:
            f.write(json.dumps({"event": event, **data}) + "\n")
            f.flush()
            os.fsync(f.fileno())
        sync_directory(STATE)

    def replace(self, path, old, new, user=None, *, create_mode=0o644):
        if old == new:
            return
        ui.step(f"Update {path}", self.preview)
        if self.preview:
            return
        with as_user(user):
            mode = stat.S_IMODE(path.lstat().st_mode) if old is not None else create_mode
        self.record(
            "replace",
            path=str(path),
            user=user.pw_name if user else None,
            mode=mode,
            old=base64.b64encode(old).decode() if old is not None else None,
            new=hashlib.sha256(new).hexdigest(),
        )
        with as_user(user):
            atomic(path, new, mode, old)
            if read_regular(path) != new:
                raise ValueError(f"Verification failed: {path}")

    def archive_manifest(self, path, original, user):
        backup = path.with_name(f".{path.name}.{self.id}.bak")
        self.record(
            "archive",
            path=str(path),
            user=user.pw_name,
            backup=str(backup),
            digest=hashlib.sha256(original).hexdigest(),
        )
        with as_user(user):
            if read_regular(path) != original:
                raise ValueError(f"Personal manifest changed: {path}")
            os.link(path, backup, follow_symlinks=False)
            sync_directory(path.parent)
            if read_regular(backup) != original or not path.samefile(backup):
                raise ValueError(f"Backup mismatch: {path}")
            path.unlink()
            sync_directory(path.parent)


def journal(identifier, *, installer=False):
    if not re.fullmatch(r"\d{8}T\d{6}Z-[0-9a-f]{8}", identifier):
        raise ValueError("Expected a transaction ID")
    log = STATE / (identifier + ".jsonl")
    st = log.lstat()
    if (
        not stat.S_ISREG(st.st_mode)
        or st.st_uid
        or st.st_mode & 0o022
        or STATE.lstat().st_uid
        or STATE.lstat().st_mode & 0o077
    ):
        raise ValueError("Unsafe transaction journal")
    events = [json.loads(line) for line in log.read_text().splitlines()]
    if installer and (not events or events[0]["event"] != "manual-install"):
        raise ValueError("Not a manual installation journal")
    return events


def rollback(identifier, preview, *, installer=False):
    events = journal(identifier, installer=installer)
    # Validate the whole journal before changing anything. Recheck each record
    # during application, since files can change after preflight.
    if not preview:
        undo(events, True, announce=False)
    undo(events, preview, announce=True)
    ui.info("New directories, groups and library copies are retained for manual review.")


def undo(events, preview, announce):
    for data in reversed(events):
        kind = data["event"]
        if kind == "permissions":
            path = Path(data["path"])
            if announce:
                ui.step(f"Restore ACLs: {path}", preview)
            with pinned(path) as fd:
                restore_acl(fd, data["before"], preview)
        elif kind == "replace":
            path = Path(data["path"])
            if announce:
                ui.step(f"Restore metadata: {path}", preview)
            with as_user(account(data["user"]) if data["user"] else None):
                old = base64.b64decode(data["old"]) if data["old"] is not None else None
                current = read_regular(path) if path.exists() else None
                if current == old:
                    continue
                if current is None or hashlib.sha256(current).hexdigest() != data["new"]:
                    raise ValueError(
                        f"{path} changed since maintenance; preserve it and review manually"
                    )
                if not preview:
                    if old is None:
                        path.unlink()
                    else:
                        atomic(path, old, data["mode"], current)
        elif kind == "archive":
            path, backup = Path(data["path"]), Path(data["backup"])
            with as_user(account(data["user"])):
                if path.exists():
                    if hashlib.sha256(read_regular(path)).hexdigest() != data["digest"]:
                        raise ValueError(f"New personal manifest at {path}; review manually")
                    continue
                if hashlib.sha256(read_regular(backup)).hexdigest() != data["digest"]:
                    raise ValueError(f"Changed backup: {backup}")
                if announce:
                    ui.step(f"Reactivate {path}", preview)
                if not preview:
                    os.link(backup, path, follow_symlinks=False)
                    sync_directory(path.parent)
        elif kind == "membership":
            import grp

            name, group = data["name"], data["group"]
            if (name in grp.getgrnam(group).gr_mem) != data["before"]:
                if announce:
                    ui.step(f"Restore membership: {name} / {group}", preview)
                if not preview:
                    subprocess.run(
                        ["gpasswd", "-a" if data["before"] else "-d", name, group], check=True
                    )
