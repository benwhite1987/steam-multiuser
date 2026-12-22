"""Read-only checks. This module does not import any administrative actions."""

import os
import platform
import re
import shutil
from collections import Counter
from datetime import date
from pathlib import Path

from . import VERSION, compat, depots, desktop, ipc, metadata, permissions, proton, runtime, writers
from .config import PRIVATE, SHARED, current_user, members, mountpoints, steam_home


class Report:
    def __init__(self):
        self.errors = self.warnings = 0

    def fail(self, message):
        self.errors += 1
        print(f"[FAIL] {message}")

    def warn(self, message):
        self.warnings += 1
        print(f"[WARN] {message}")

    def finish(self):
        print(f"{self.errors} issue(s), {self.warnings} warning(s). No changes made.")
        return int(bool(self.errors))


def legacy_hook():
    pam = Path("/etc/pam.d/system-login")
    if not pam.is_file():
        return False
    for line in pam.read_text().splitlines():
        words = line.partition("#")[0].split()
        if (
            words[:1] == ["session"]
            and "pam_exec.so" in words
            and "/usr/local/bin/steam-session-mount.sh" in words
        ):
            return True
    return False


def isolation(cfg, report):
    if legacy_hook():
        report.warn(
            "Legacy PAM hook changes a system-wide mount on login; sessions are not isolated"
        )
    mounted = mountpoints()
    for name in PRIVATE:
        target = cfg.apps / name
        if target.is_symlink():
            report.fail(f"{name}: unexpected symlink")
        elif target in mounted:
            if os.geteuid() == 0:
                print(f"{name}: mounted; root is not the gaming identity")
            else:
                private = steam_home(current_user()) / "steamapps" / name
                if not private.is_dir() or not private.samefile(target):
                    report.fail(f"{name}: mount does not match this user's directory")
                else:
                    print(f"{name}: mounted from the current user's directory")
        elif not target.is_dir():
            report.fail(f"{name}: mount target missing")
        elif target.stat().st_mode & 0o777:
            report.warn(f"{name}: shared directory visible outside an isolated Steam launch")
        else:
            print(f"{name}: inactive, locked mount target")


def inspect_manifests(cfg, gid, report):
    apps, states = {}, Counter()
    bad = missing = 0
    for path in metadata.manifests(cfg.apps):
        try:
            record = metadata.manifest(path)
            apps[record["appid"]] = record.get("SizeOnDisk", "0")
            states[record.get("StateFlags", "absent")] += 1
            bad += bool(permissions.problems(path, gid))
            missing += not (cfg.apps / "common" / record["installdir"]).is_dir()
        except (OSError, ValueError, TypeError) as exc:
            report.fail(f"{path.name!r}: {exc}")
    print(f"Shared apps: {len(apps)}. Steam StateFlags (informational): {dict(states)}")
    if missing:
        report.fail(f"{missing} manifest(s) without their installation directory")
    if bad:
        report.fail(f"{bad} manifest(s) have group or effective permission problems")
    return apps


def recent_log_errors(home, report):
    today = date.today().isoformat().encode()
    for filename, pattern in (
        ("content_log.txt", b"disk write|not writable"),
        ("cloud_log.txt", b"error|fail|conflict"),
    ):
        path = home / "logs" / filename
        if not path.is_file() or path.is_symlink():
            continue
        with path.open("rb") as f:
            f.seek(max(0, os.fstat(f.fileno()).st_size - 256 * 1024))
            count = sum(today in line and bool(re.search(pattern, line, re.I)) for line in f)
        if count:
            report.warn(f"{filename}: {count} recent error line(s) today, possibly resolved")


def registrations(user, cfg, shared, report):
    home = steam_home(user)
    shared = proton.shared_for(home, shared)
    found = False
    for path in metadata.registrations(home):
        try:
            data = metadata.parse(metadata.read_regular(path).decode())
            found = True
            item = metadata.entry(data, cfg.library)
            label = f"{user.pw_name}/{path.parent.name}"
            if item is None:
                report.fail(f"{label}: shared library not registered")
                continue
            apps = item.get("apps", {})
            if not isinstance(apps, dict):
                raise ValueError("Invalid apps block")
            missing, extra = shared.keys() - apps.keys(), apps.keys() - shared.keys()
            print(f"{label}: {len(apps)} shared app(s) registered")
            if missing or extra:
                report.warn(f"{label}: {len(missing)} missing and {len(extra)} extra app IDs")
        except FileNotFoundError:
            continue
        except (OSError, ValueError) as exc:
            report.fail(f"{path}: {exc}")
    if not found:
        report.warn(f"{user.pw_name}: no readable Steam registration yet")
    if os.getuid() != 0:
        recent_log_errors(home, report)


def check(cfg, *, deep=False, status=False):
    report = Report()
    print(f"steam-multiuser {VERSION} | {cfg.library} | group: {cfg.group}")
    try:
        distro = platform.freedesktop_os_release().get("PRETTY_NAME", "Linux")
    except OSError:
        distro = "Linux"
    print(f"{distro} | desktop: {os.environ.get('XDG_CURRENT_DESKTOP', 'unknown')}")
    public = Path("/usr/local/bin/steam-multiuser.sh")
    if public.is_file():
        try:
            text = public.read_text(errors="replace")
        except OSError:
            text = ""
        if "steam_multiuser/cli.py" not in text:
            report.warn(
                "Legacy /usr/local/bin/steam-multiuser.sh found; upgrade v2 to replace that command"
            )
    for tool in ("getfacl", "setfacl", "rsync", "bwrap"):
        if not shutil.which(tool):
            report.warn(f"{tool} unavailable for maintenance or isolated launch")
    try:
        gid = cfg.gid
        users = members(cfg)
    except ValueError as exc:
        report.fail(exc)
        return report.finish()
    print(f"Enrolled users: {len(users)}")
    if not users:
        report.warn("No users enrolled")
    if os.getuid():
        user = current_user()
        if user.pw_name not in {u.pw_name for u in users}:
            report.warn("Current account is not enrolled")
        elif gid not in {*os.getgroups(), os.getegid()}:
            report.fail("Group is not active in this session; log out and in again")
        users = [user]
    for path in [cfg.library, cfg.apps, *(cfg.apps / d for d in SHARED)]:
        if path.is_symlink() or not path.is_dir():
            report.fail(f"{path}: missing directory or unexpected symlink")
            if path in (cfg.library, cfg.apps):
                return report.finish()
            continue
        issues = permissions.problems(path, gid)
        if path.lstat().st_uid != 0:
            issues.append("not root-owned")
        if issues:
            report.fail(f"{path}: {', '.join(issues)}")
    isolation(cfg, report)
    ipc.diagnose(report)
    writers.diagnose(cfg, report)
    depots.diagnose(cfg, report, status=status)
    if not status:
        shared = inspect_manifests(cfg, gid, report)
        for user in users:
            registrations(user, cfg, shared, report)
        if os.getuid():
            home = steam_home(current_user())
            try:
                proton.check_cloud_ids(home)
            except (OSError, ValueError):
                report.fail(
                    "Cannot safely launch private Proton. Check registrations and preview --migrate-proton-ids --dry-run"
                )
            compat.diagnose(home, report)
            proton.diagnose(cfg, home, report.warn)
            runtime.diagnose(cfg, home, report)
            desktop.diagnose(report)
    if deep:
        count = bad = 0
        unreadable = []
        # Old pressure-vessel staging trees can contain another user's mode-0700
        # scratch data. They aren't game files or part of a runtime payload.
        scratch = {
            cfg.apps / "common" / runtime.RUNTIMES[appid][0] / "var"
            for appid in runtime.installed(cfg)
        }
        if scratch:
            print("Deep scan excludes legacy pressure-vessel var/ scratch directories")
        for path in permissions.children(cfg, unreadable.append, excluded=scratch):
            count += 1
            try:
                issues = permissions.problems(path, gid)
            except OSError as exc:
                unreadable.append(exc)
                continue
            if issues:
                bad += 1
                if bad <= 3:
                    print(f"  Example: {str(path)!r}")
        print(f"Deep scan: {count} game, workshop and staging entries")
        if bad:
            report.warn(
                f"{bad} entries differ from shared policy; runtime files can be intentionally read-only"
            )
        if unreadable:
            report.fail(
                f"Incomplete scan: {len(unreadable)} unreadable paths; first: {unreadable[0]}"
            )
    return report.finish()
