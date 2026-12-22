"""Read-only checks. This module does not import any administrative actions."""

import os
import platform
import re
import shutil
import sys
from collections import Counter
from datetime import date
from pathlib import Path

from . import VERSION, compat, depots, desktop, ipc, metadata, permissions, proton, runtime, ui, writers
from .config import PRIVATE, SHARED, current_user, members, mountpoints, steam_home


class Report:
    def __init__(self):
        self.errors = self.warnings = 0

    def fail(self, message):
        self.errors += 1
        ui.fail(message)

    def warn(self, message):
        self.warnings += 1
        ui.warn(message)

    def finish(self):
        ui.header("SUMMARY")
        ui.emit()
        summary = f"{self.errors} issue(s), {self.warnings} warning(s). No changes made."
        if self.errors == 0 and self.warnings == 0:
            ui.emit(ui.paint("All checks passed. Setup looks correct.", ui.GREEN + ui.BOLD))
        elif self.errors == 0:
            ui.emit(ui.paint(f"{self.warnings} warning(s), no hard failures.", ui.YELLOW))
        else:
            ui.emit(ui.paint(f"{self.errors} issue(s), {self.warnings} warning(s).", ui.RED))
        ui.emit(summary)
        ui.emit()
        ui.info("Diagnose only:     steam-multiuser.sh --check")
        ui.info("Quick status:      steam-multiuser.sh --status")
        ui.info("Repair preview:    sudo steam-multiuser.sh --repair --dry-run")
        ui.info("Add a new user:    sudo steam-multiuser.sh --add USERNAME")
        ui.info("Isolated launch:   steam-multiuser.sh --launch")
        ui.info("Detailed help:     steam-multiuser.sh --help")
        ui.emit()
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
    else:
        ui.passed("No legacy PAM session hook is active")
    mounted = mountpoints()
    for name in PRIVATE:
        target = cfg.apps / name
        if target.is_symlink():
            report.fail(f"{name}: unexpected symlink")
        elif target in mounted:
            if os.geteuid() == 0:
                ui.info(f"{name}: mounted; root is not the gaming identity")
            else:
                private = steam_home(current_user()) / "steamapps" / name
                if not private.is_dir() or not private.samefile(target):
                    report.fail(f"{name}: mount does not match this user's directory")
                else:
                    ui.passed(f"{name}: mounted from the current user's directory")
        elif not target.is_dir():
            report.fail(f"{name}: mount target missing")
        elif target.stat().st_mode & 0o777:
            report.warn(f"{name}: shared directory visible outside an isolated Steam launch")
        else:
            ui.passed(f"{name}: inactive, locked mount target")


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
    ui.info(f"Shared apps: {len(apps)}. Steam StateFlags (informational): {dict(states)}")
    if missing:
        report.fail(f"{missing} manifest(s) without their installation directory")
    elif apps:
        ui.passed("Every shared manifest has an installation directory")
    if bad:
        report.fail(f"{bad} manifest(s) have group or effective permission problems")
    elif apps:
        ui.passed("Shared manifests match the group permission policy")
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
            line = f"{label}: {len(apps)} shared app(s) registered"
            if missing or extra:
                ui.info(line)
                report.warn(f"{label}: {len(missing)} missing and {len(extra)} extra app IDs")
            else:
                ui.passed(line)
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
    if ui.color_enabled(sys.stdout):
        ui.banner(cfg.library)
    ui.header("0. HOST")
    ui.info(f"steam-multiuser {VERSION} | {cfg.library} | group: {cfg.group}")
    try:
        distro = platform.freedesktop_os_release().get("PRETTY_NAME", "Linux")
    except OSError:
        distro = "Linux"
    ui.info(f"{distro} | desktop: {os.environ.get('XDG_CURRENT_DESKTOP', 'unknown')}")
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
        else:
            ui.passed("Public command is the v2 launcher")
    missing_tools = [tool for tool in ("getfacl", "setfacl", "rsync", "bwrap") if not shutil.which(tool)]
    for tool in missing_tools:
        report.warn(f"{tool} unavailable for maintenance or isolated launch")
    if not missing_tools:
        ui.passed("Maintenance and launch tools are available")
    try:
        gid = cfg.gid
        users = members(cfg)
    except ValueError as exc:
        report.fail(exc)
        return report.finish()
    ui.header("1. USERS")
    ui.info(f"Enrolled users: {len(users)}")
    if not users:
        report.warn("No users enrolled")
    else:
        ui.passed(f"{len(users)} enrolled user(s) in {cfg.group}")
    if os.getuid():
        user = current_user()
        if user.pw_name not in {u.pw_name for u in users}:
            report.warn("Current account is not enrolled")
        elif gid not in {*os.getgroups(), os.getegid()}:
            report.fail("Group is not active in this session; log out and in again")
        else:
            ui.passed(f"Current account {user.pw_name} is enrolled and the group is active")
        users = [user]
    ui.header("2. LIBRARY PERMISSIONS")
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
        else:
            ui.passed(f"{path}: shared directory policy is in place")
    ui.header("3. ISOLATION")
    isolation(cfg, report)
    ui.header("4. STEAM IPC")
    ipc.diagnose(report)
    writers.diagnose(cfg, report)
    ui.header("5. SHARED LIBRARY")
    depots.diagnose(cfg, report, status=status)
    if not status:
        shared = inspect_manifests(cfg, gid, report)
        ui.header("6. REGISTRATIONS")
        for user in users:
            registrations(user, cfg, shared, report)
        if os.getuid():
            home = steam_home(current_user())
            ui.header("7. COMPATIBILITY AND PRIVATE TOOLS")
            try:
                proton.check_cloud_ids(home)
            except (OSError, ValueError):
                report.fail(
                    "Cannot safely launch private Proton. Check registrations and preview --migrate-proton-ids --dry-run"
                )
            else:
                ui.passed("Private Proton AutoCloud IDs are safe to launch")
            compat.diagnose(home, report)
            proton.diagnose(cfg, home, report.warn)
            runtime.diagnose(cfg, home, report)
            ui.header("8. DESKTOP")
            desktop.diagnose(report)
    if deep:
        ui.header("9. DEEP SCAN")
        count = bad = 0
        unreadable = []
        # Old pressure-vessel staging trees can contain another user's mode-0700
        # scratch data. They aren't game files or part of a runtime payload.
        scratch = {
            cfg.apps / "common" / runtime.RUNTIMES[appid][0] / "var"
            for appid in runtime.installed(cfg)
        }
        if scratch:
            ui.info("Deep scan excludes legacy pressure-vessel var/ scratch directories")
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
                    ui.info(f"  Example: {str(path)!r}")
        ui.info(f"Deep scan: {count} game, workshop and staging entries")
        if bad:
            report.warn(
                f"{bad} entries differ from shared policy; runtime files can be intentionally read-only"
            )
        if unreadable:
            report.fail(
                f"Incomplete scan: {len(unreadable)} unreadable paths; first: {unreadable[0]}"
            )
        elif not bad:
            ui.passed("Deep scan found no unreadable paths")
    return report.finish()
