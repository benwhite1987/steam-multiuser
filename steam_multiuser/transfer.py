"""Offline, copy-first transfers. Never recursively remove a library or game."""

import hashlib
import os
import shutil
import stat
import subprocess
from dataclasses import dataclass
from pathlib import Path

from . import admin, metadata, proton, ui
from .config import (
    CONF,
    PRIVATE,
    Config,
    library_path,
    members,
    mountpoints,
    steam_home,
)
from .diagnostics import legacy_hook
from .transaction import as_user, offline, sync_directory


def reject_mounts(path):
    if any(path in target.parents for target in mountpoints()):
        raise ValueError(f"Nested mounts below {path}; unmount them separately before transferring")


def tree_size(root, exclude_private=False):
    """Count allocated input conservatively and reject special files, never follow links."""
    if root.resolve(strict=True) != root or not root.is_dir():
        raise ValueError(f"Expected a real directory: {root}")
    reject_mounts(root)
    excluded = {root / "steamapps" / name for name in PRIVATE} if exclude_private else set()
    size = 0
    pending = [root]
    while pending:
        for child in pending.pop().iterdir():
            if child in excluded:
                continue
            info = child.lstat()
            if stat.S_ISDIR(info.st_mode):
                pending.append(child)
            elif stat.S_ISREG(info.st_mode):
                size += info.st_size
            elif not stat.S_ISLNK(info.st_mode):
                raise ValueError(f"Unexpected special file: {child}")
    return size


def verify(source, dest, excludes=()):
    if dest.is_symlink() or not dest.is_dir():
        raise ValueError(f"Invalid transfer destination: {dest}")
    # --delete is only ever passed to a dry run: report extra files as conflicts.
    result = subprocess.run(
        [
            "rsync",
            "--dry-run",
            "--checksum",
            "--recursive",
            "--links",
            "--itemize-changes",
            "--delete",
            *excludes,
            "--",
            f"{source}/",
            f"{dest}/",
        ],
        stdout=subprocess.PIPE,
        check=True,
    )
    if result.stdout:
        raise ValueError(f"Conflicting or incomplete copy: {source} and {dest}. Both retained.")


def fingerprint(user, directory):
    """Compare two private trees without giving one account access to another's home."""
    digest = hashlib.sha256()
    with as_user(user):
        for parent, dirs, files in os.walk(directory, onerror=raise_error):
            dirs.sort()
            for name in sorted(dirs + files):
                path = Path(parent) / name
                mode = path.lstat().st_mode
                digest.update(os.fsencode(path.relative_to(directory)) + b"\0")
                if stat.S_ISREG(mode):
                    with path.open("rb") as f:
                        digest.update(b"f" + hashlib.file_digest(f, "sha256").digest())
                elif stat.S_ISLNK(mode):
                    digest.update(b"l" + os.fsencode(os.readlink(path)) + b"\0")
                elif stat.S_ISDIR(mode):
                    digest.update(b"d")
                else:
                    raise ValueError(f"Unsupported file: {path}")
    return digest.digest()


def raise_error(exc):
    raise exc


def space(parent, required):
    available = shutil.disk_usage(parent).free
    if required > available:
        raise ValueError(f"Need {required:,} bytes but only {available:,} available at {parent}")


def copy_tree(source, stage, *, relocate=False):
    options = (
        ["-aHAX", "--no-devices", "--no-specials"]
        if relocate
        else [
            "-rltH",
            "--perms",
            "--chmod=Dg+rws,Fg+rw,Fu-s,Fg-s",
        ]
    )
    excludes = [f"--exclude=/steamapps/{name}" for name in PRIVATE] if relocate else []
    stage.mkdir(mode=0o700)
    subprocess.run(
        ["rsync", *options, "--fsync", *excludes, "--", f"{source}/", f"{stage}/"], check=True
    )
    verify(source, stage, excludes)


def publish(stage, dest):
    if dest.exists() or dest.is_symlink():
        raise ValueError(f"Destination appeared during transfer: {dest}")
    stage.rename(dest)
    sync_directory(dest.parent)


def move(cfg, value, txn):
    target = library_path(value)
    if target == cfg.library or cfg.library in target.parents or target in cfg.library.parents:
        raise ValueError("Source and destination must be disjoint")
    admin.managed_library(cfg)
    admin.trusted_parent(target)
    if target.exists() or target.is_symlink():
        raise ValueError(f"Destination already exists: {target}")
    if legacy_hook():
        raise ValueError("Retire the legacy PAM hook before relocation; it embeds the old path")
    required = tree_size(cfg.library, exclude_private=True)
    space(target.parent, required)
    new = Config(target, cfg.group)
    old = metadata.read_regular(CONF) if CONF.exists() else None
    edits = []
    for user in members(cfg):
        edits.extend(admin.registration_plan(user, target, {}, previous=cfg.library))
    ui.step(
        f"Copy and verify {required:,} bytes to {target}; update {len(edits)} registration(s)",
        txn.preview,
    )
    ui.info(f"Retain {cfg.library} including all private data. No cleanup or unmount.")
    if txn.preview:
        return
    stage = target.with_name(f".steam-transfer-{txn.id}")
    txn.record("copy", source=str(cfg.library), stage=str(stage), target=str(target))
    copy_tree(cfg.library, stage, relocate=True)
    for name in PRIVATE:
        (stage / "steamapps" / name).mkdir(mode=0)
    offline()
    publish(stage, target)
    admin.repair(new, txn)
    for edit in edits:
        txn.replace(*edit)
    txn.replace(CONF, old, new.serialize().encode())


@dataclass
class Game:
    user: object
    path: Path
    record: dict
    original: bytes
    directory: Path
    workshop: Path | None


def migration_plan(cfg, users):
    games, required = [], 0
    planned = {}
    workshop = {}
    shared = {}
    for path in metadata.manifests(cfg.apps):
        item = metadata.manifest(path)
        shared.setdefault(item["installdir"], set()).add(item["appid"])
    for user in users:
        with as_user(user):
            root = steam_home(user) / "steamapps"
            if not root.is_dir():
                continue
            root = root.resolve(strict=True)
            if (
                root in (cfg.apps, cfg.library)
                or cfg.library in root.parents
                or root in cfg.library.parents
            ):
                raise ValueError("Overlapping personal and shared libraries")
            for path in metadata.manifests(root):
                record = metadata.manifest(path)
                if record["appid"] in proton.VALVE:
                    ui.info(f"Keeping personal Proton installation and manifest: {path}")
                    continue
                if not any(p.is_file() for p in metadata.registrations(steam_home(user))):
                    raise ValueError(f"Initialize Steam registration for {user.pw_name} first")
                if record.get("StateFlags") != "4":
                    raise ValueError(
                        f"Unfinished installation: {path}; finish updates in Steam first"
                    )
                folder = record["installdir"]
                source = root / "common" / folder
                size = tree_size(source)
                ident = (record["appid"], folder, record.get("buildid"))
                if folder in shared and ident[0] not in shared[folder]:
                    raise ValueError(f"Directory belongs to a different shared app: {folder}")
                for other in planned:
                    if (ident[0] == other[0] or ident[1] == other[1]) and ident != other:
                        raise ValueError(f"Conflicting AppID, build or directory: {folder}")
                dest = cfg.apps / "common" / folder
                existing = cfg.apps / path.name
                if existing.exists():
                    obj = metadata.manifest(existing)
                    if (obj["appid"], obj["installdir"], obj.get("buildid")) != ident:
                        raise ValueError(f"Different shared build: {existing}")
                    if obj.get("StateFlags") != "4":
                        raise ValueError(f"Shared installation incomplete: {existing}")
                if dest.exists() or dest.is_symlink():
                    verify(source, dest)
                elif ident not in planned:
                    required += size
                content = root / "workshop/content" / ident[0]
                if content.exists():
                    content_size = tree_size(content)
                    dest_content = cfg.apps / "workshop/content" / ident[0]
                    if dest_content.exists():
                        verify(content, dest_content)
                    elif ident[0] not in workshop:
                        required += content_size
                    workshop.setdefault(ident[0], []).append((user, content))
                else:
                    content = None
                games.append(Game(user, path, record, metadata.read_regular(path), source, content))
                planned.setdefault(ident, []).append((user, source))
    for copies in [*planned.values(), *workshop.values()]:
        if len(copies) > 1 and len({fingerprint(*copy) for copy in copies}) != 1:
            raise ValueError(f"Different content in duplicate installations: {copies[0][1].name}")
    return games, required


def migrate(cfg, txn):
    admin.managed_library(cfg)
    if (cfg.apps / "common").is_symlink() or not (cfg.apps / "common").is_dir():
        raise ValueError("Missing shared common directory; run --init")
    users = members(cfg)
    games, required = migration_plan(cfg, users)
    space(cfg.apps, required)
    ui.info(f"{len(games)} personal installation(s), up to {required:,} new bytes")
    ui.info("Original game trees, Workshop content and unmatched folders remain in place.")
    if not games:
        return
    apps = admin.inventory(cfg.apps)
    for game in games:
        size = game.record.get("SizeOnDisk", "0")
        if not isinstance(size, str) or not size.isdecimal():
            raise ValueError(f"Invalid SizeOnDisk in {game.path}")
        apps.setdefault(game.record["appid"], size)
    edits = []
    for user in users:
        ids = {game.record["appid"] for game in games if game.user == user}
        edits.extend(admin.registration_plan(user, cfg.library, apps, migrated=ids))
    # Stage and verify every game before publishing any manifest. Repeated
    # installations are compared against the first copy, never discarded by name.
    for game in games:
        dest = cfg.apps / "common" / game.directory.name
        ui.step(f"{game.user.pw_name}: {game.path.name} -> {dest}", txn.preview)
        if txn.preview:
            continue
        copies = [(game.directory, dest)]
        if game.workshop:
            copies.append((game.workshop, cfg.apps / "workshop/content" / game.record["appid"]))
        for source, target in copies:
            stage = target.with_name(f".steam-transfer-{txn.id}-{game.record['appid']}")
            txn.record("copy", source=str(source), stage=str(stage), target=str(target))
            with as_user(game.user):
                if target.parent.resolve() != target.parent:
                    raise ValueError(f"Refusing linked destination: {target.parent}")
                if not target.parent.exists():
                    target.parent.mkdir(mode=0o2775)
                if target.exists():
                    verify(source, target)
                else:
                    copy_tree(source, stage)
                    publish(stage, target)
    if txn.preview:
        return
    offline()
    for game in games:
        target = cfg.apps / game.path.name
        if not target.exists():
            txn.replace(target, None, game.original)
            admin.fix_permissions(target, cfg.gid, txn)
    if admin.inventory(cfg.apps) != apps:
        raise ValueError("Shared inventory changed during transfer; retaining personal manifests")
    for edit in edits:
        txn.replace(*edit)
    for game in games:
        txn.archive_manifest(game.path, game.original, game.user)
