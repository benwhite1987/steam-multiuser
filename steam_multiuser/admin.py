"""Explicit maintenance actions. Never repair arbitrary home or runtime trees."""

import grp
import os
import stat
import subprocess

from . import metadata, permissions, proton, ui
from .config import PRIVATE, SHARED, account, mountpoints, steam_home
from .transaction import acl_state, as_user, pinned


def trusted_parent(path):
    for directory in path.parents:
        st = directory.lstat()
        if not stat.S_ISDIR(st.st_mode) or st.st_uid or st.st_mode & 0o022:
            raise ValueError(f"Expected root-owned, non-writable parent: {directory}")


def managed_library(cfg):
    trusted_parent(cfg.library)
    for directory in (cfg.library, cfg.apps):
        st = directory.lstat()
        if not stat.S_ISDIR(st.st_mode) or st.st_uid or st.st_mode & 0o002:
            raise ValueError(f"Expected root-owned library directory: {directory}")
    mounts = mountpoints()
    if any(p in mounts for p in [cfg.apps, *(cfg.apps / d for d in SHARED)]):
        raise ValueError("Nested shared mounts require manual review")


def fix_permissions(path, gid, txn):
    if not permissions.problems(path, gid):
        return False
    with pinned(path) as fd:
        st = os.fstat(fd)
        directory = stat.S_ISDIR(st.st_mode)
        if directory and st.st_uid:
            raise ValueError(f"Refusing non-root managed directory: {path}")
        if not directory and (st.st_mode & 0o6000 or not path.match("appmanifest_*.acf")):
            raise ValueError(f"Not a managed manifest: {path}")
        if txn.preview:
            return True
        txn.record("permissions", path=str(path), before=acl_state(fd))
        if st.st_gid != gid:
            os.fchown(fd, -1, gid)
        if directory:
            os.fchmod(fd, stat.S_IMODE(st.st_mode) | 0o2770)
            acl = f"g:{gid}:rwx,d:g:{gid}:rwx"
        else:
            acl = f"g:{gid}:rwX"
        subprocess.run(
            ["setfacl", "-m", acl, "--", f"/proc/self/fd/{fd}"], pass_fds=(fd,), check=True
        )
        if not os.path.samestat(os.fstat(fd), path.lstat()) or permissions.problems(path, gid):
            raise ValueError(f"Permission verification failed: {path}")
    return True


def repair(cfg, txn):
    managed_library(cfg)
    gid = cfg.gid
    directories = [cfg.library, cfg.apps, *(cfg.apps / name for name in SHARED)]
    for path in directories:
        if not path.is_dir() or path.is_symlink():
            raise ValueError(f"Missing or invalid directory: {path}; review --init")
    count = sum(fix_permissions(path, gid, txn) for path in directories)
    changed = 0
    for path in metadata.manifests(cfg.apps):
        metadata.manifest(path)
        changed += fix_permissions(path, gid, txn)
    ui.step(
        f"Permission changes: {count} directories, {changed} manifests. No content edits.",
        txn.preview,
    )


def initialize(cfg, txn):
    trusted_parent(cfg.library)
    if cfg.library.exists():
        if cfg.library.is_symlink() or not cfg.library.is_dir() or cfg.library.stat().st_uid:
            raise ValueError("Expected a real root-owned library directory")
        if not cfg.apps.is_dir() and any(p.name != "lost+found" for p in cfg.library.iterdir()):
            raise ValueError("Refusing to initialize a nonempty directory without steamapps")
    if cfg.apps.is_symlink():
        raise ValueError("Refusing a linked steamapps directory")
    try:
        grp.getgrnam(cfg.group)
    except KeyError:
        ui.step(f"Create group {cfg.group}", txn.preview)
        if not txn.preview:
            subprocess.run(["groupadd", cfg.group], check=True)
    for path in (cfg.library, cfg.apps, *(cfg.apps / key for key in SHARED + PRIVATE)):
        private = path.parent == cfg.apps and path.name in PRIVATE
        if path.is_symlink():
            raise ValueError(f"Refusing linked directory {path}")
        if path.exists():
            if not path.is_dir():
                raise ValueError(f"Not a directory: {path}")
            if not private and path.stat().st_uid:
                raise ValueError(f"Expected root-owned directory: {path}")
            continue
        ui.step(f"Create {path}", txn.preview)
        if not txn.preview:
            path.mkdir(mode=0 if private else 0o750)
    if not txn.preview:
        repair(cfg, txn)
    else:
        ui.info("Set group ownership, setgid and ACLs on shared directories and manifests")


def inventory(apps):
    result = {}
    for path in metadata.manifests(apps):
        record = metadata.manifest(path)
        if not (apps / "common" / record["installdir"]).is_dir():
            raise ValueError(f"Game files missing for {path}; refusing registration")
        size = record.get("SizeOnDisk", "0")
        if not isinstance(size, str) or not size.isdecimal():
            raise ValueError(f"Invalid SizeOnDisk in {path}")
        result[record["appid"]] = size
    return result


def registration_plan(user, library, apps, *, previous=None, remove=False, migrated=()):
    edits = []
    with as_user(user):
        home = steam_home(user)
        apps = proton.shared_for(home, apps)
        for path in metadata.registrations(home):
            try:
                old = metadata.read_regular(path)
            except FileNotFoundError:
                continue
            data = metadata.parse(old.decode())
            entries = metadata.folders(data)
            item = metadata.entry(data, previous or library)
            removed = False
            if migrated:
                local = metadata.entry(data, home) or {}
                local_apps = local.get("apps", {})
                if not isinstance(local_apps, dict):
                    raise ValueError(f"Invalid personal apps block: {path}")
                for appid in migrated:
                    if appid in local_apps:
                        del local_apps[appid]
                        removed = True
            if remove:
                if item is None:
                    continue
                del entries[next(k for k, v in entries.items() if v is item)]
            elif previous:
                if item is None:
                    continue
                if metadata.entry(data, library) is not None:
                    raise ValueError(f"Destination already registered in {path}")
                item["path"] = str(library)
            else:
                if item is None:
                    index = 1 + max((int(k) for k in entries if k.isdecimal()), default=0)
                    item = entries[str(index)] = {
                        "path": str(library),
                        "label": "",
                        "contentid": "0",
                    }
                if item.get("apps") == apps and not removed:
                    continue
                item["apps"] = apps
            edits.append((path, old, metadata.serialize(data).encode(), user))
    return edits


def enroll(cfg, name, remove, txn):
    managed_library(cfg)
    user = account(name)
    group = grp.getgrnam(cfg.group)
    primary = user.pw_gid == group.gr_gid
    enrolled = name in group.gr_mem
    if remove and primary:
        raise ValueError("Cannot remove a user's primary group")
    if remove and not enrolled:
        raise ValueError("Account is not enrolled")
    edits = registration_plan(
        user, cfg.library, {} if remove else inventory(cfg.apps), remove=remove
    )
    if not primary and enrolled == remove:
        ui.step(
            f"{'Remove' if remove else 'Add'} {name} {'from' if remove else 'to'} {cfg.group}",
            txn.preview,
        )
        if not txn.preview:
            txn.record("membership", name=name, group=cfg.group, before=enrolled)
            subprocess.run(["gpasswd", "-d" if remove else "-a", name, cfg.group], check=True)
            if (name in grp.getgrnam(cfg.group).gr_mem) == remove:
                raise ValueError("Group membership change did not take effect")
    for edit in edits:
        txn.replace(*edit)
    if not edits:
        ui.info("No registration edits. If Steam is not initialized, run it once then repeat --add.")
    ui.info("Log out and in again after membership changes.")
