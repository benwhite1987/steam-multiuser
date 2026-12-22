#!/usr/bin/python3 -IB
"""Offline rescue of KCD's indexed WinSavedGames files after a failed AutoCloud restore."""

import argparse
import hashlib
import os
import shutil
import stat
import sys
import tempfile
from datetime import UTC, datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from steam_multiuser import config, metadata, transaction
from steam_multiuser.private import owned_directory

GAME = "379430"
SAVES = Path("kingdomcome/saves")


def require(condition, message):
    if not condition:
        raise ValueError(message)


def offline():
    transaction.offline()
    for proc in Path("/proc").glob("[0-9]*/comm"):
        try:
            if proc.stat().st_uid == os.getuid() and proc.read_bytes().strip().lower() in (
                b"kingdomcome.exe",
                b"wineserver",
                b"wine64-preloader",
            ):
                raise ValueError("Close KCD and Wine before recovery")
        except (FileNotFoundError, ProcessLookupError):
            continue


def verify(path, row):
    info = path.lstat()
    require(
        path.resolve(strict=True) == path
        and stat.S_ISREG(info.st_mode)
        and info.st_uid == os.getuid(),
        "Unexpected save type, path or ownership",
    )
    require(info.st_size > 0 and str(info.st_size) == row["size"], "Save length mismatch")
    with path.open("rb") as stream:
        digest = hashlib.file_digest(stream, "sha1").hexdigest()
    require(digest == row["sha"].lower(), "Save does not match Steam's local index")
    return info


def check_tree(root, rows, *, allow_missing=False):
    require(root.resolve(strict=True) == root, "Linked save directory")
    present = {}
    for item in root.iterdir():
        require(not item.is_symlink(), "Unexpected symlink in saves")
        if not item.is_dir():
            require(item.name == "steam_autocloud.vdf", "Unrecognized file in save root")
            continue
        for path in item.iterdir():
            rel = path.relative_to(root)
            require(rel in rows, "Unexpected local data: review before restoring")
            present[rel] = verify(path, rows[rel])
    require(allow_missing or set(present) == set(rows), "Incomplete save set")
    return present


def publish(src, dest, row):
    # Each destination gets a new inode. The temporary name is on the same
    # filesystem so publication via link(2) cannot overwrite an existing save.
    owned_directory(dest.parent, create=True)
    info = verify(src, row)
    with tempfile.NamedTemporaryFile(dir=dest.parent, delete=False) as tmp:
        part = Path(tmp.name)
        try:
            with src.open("rb") as stream:
                shutil.copyfileobj(stream, tmp)
            tmp.flush()
            os.utime(part, ns=(info.st_atime_ns, info.st_mtime_ns))
            os.fsync(tmp.fileno())
            verify(part, row)
            os.link(part, dest, follow_symlinks=False)
        finally:
            part.unlink(missing_ok=True)
    transaction.sync_directory(dest.parent)


def recover(steam, backup_parent, *, apply, expected=None):
    offline()
    indices = list((steam / "userdata").glob(f"*/{GAME}/remotecache.vdf"))
    require(len(indices) == 1, "Need exactly one KCD account index; do not mix accounts")
    index = indices[0]
    require(index.resolve(strict=True) == index, "Linked Cloud index")
    original = metadata.read_regular(index)
    entries = metadata.parse(original.decode())[GAME]
    rows = {}
    for name, row in entries.items():
        if not name.lower().endswith(".whs"):
            continue
        path = Path(name.replace("\\", "/"))
        require(
            path.parent.parent == SAVES
            and path.parent.name.startswith("playline")
            and row["root"] == "9"
            and row["syncstate"] == "1"
            and row["persiststate"] == "0",
            "Unrecognized or unsynchronized KCD index entry",
        )
        rel = path.relative_to(SAVES)
        require(rel not in rows, "Duplicate save path")
        rows[rel] = row
    require(rows and (expected is None or len(rows) == expected), "Unexpected save count")
    source = index.parent / "ac/WinSavedGames" / SAVES
    active = (
        steam / "steamapps/compatdata" / GAME / "pfx/drive_c/users/steamuser/Saved Games" / SAVES
    )
    check_tree(source, rows)
    owned_directory(active)
    present = check_tree(active, rows, allow_missing=True)
    print(f"Verified {len(rows)} AutoCloud saves; {len(present)} matching saves already active")
    if not apply or len(present) == len(rows):
        return
    for parent in (backup_parent.parent, backup_parent):
        owned_directory(parent, create=True)
    require(
        backup_parent.resolve() == backup_parent and not backup_parent.is_relative_to(steam),
        "Backup must be outside Steam",
    )
    size = sum(int(row["size"]) for row in rows.values())
    for path in (backup_parent, active):
        require(shutil.disk_usage(path).free > 2 * size, "Insufficient space for recovery")
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    backup = Path(tempfile.mkdtemp(prefix=f"kcd-{GAME}-{stamp}-", dir=backup_parent))
    print(f"Independent backup: {backup}", flush=True)
    transaction.atomic(backup / index.name, original, 0o600, None)
    saves = backup / "saves"
    saves.mkdir(mode=0o700)
    for rel, row in rows.items():
        publish(source / rel, saves / rel, row)
    transaction.sync_directory(saves)
    transaction.sync_directory(backup)
    transaction.sync_directory(backup_parent)
    check_tree(saves, rows)
    require(metadata.read_regular(backup / index.name) == original, "Backup index changed")
    print(f"Backup verified: {len(rows)} files, {size:,} bytes", flush=True)
    offline()
    require(metadata.read_regular(index) == original, "Steam index changed during backup")
    present = check_tree(active, rows, allow_missing=True)
    for rel, row in rows.items():
        if rel not in present:
            publish(saves / rel, active / rel, row)
    transaction.sync_directory(active)
    for directory in (source, saves, active):
        check_tree(directory, rows)
    require(metadata.read_regular(index) == original, "Steam index changed during recovery")
    print(f"All {len(rows)} saves verified in source, independent backup and active prefix")
    return backup


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--apply", action="store_true", help="back up and restore missing saves")
    cli.add_argument("--expected", type=int, help="require this exact number of indexed saves")
    args = cli.parse_args()
    if not os.getuid():
        cli.error("Run without sudo")
    user = config.current_user()
    try:
        recover(
            config.steam_home(user).resolve(),
            Path(user.pw_dir) / "Backups/steam-multiuser",
            apply=args.apply,
            expected=args.expected,
        )
    except (OSError, ValueError, KeyError, TypeError) as exc:
        cli.error(str(exc))
