"""Detect concurrent Steam clients and shared-library update activity."""

import os
from pathlib import Path

from .config import members
from . import depots


def steam_uids():
    found = {}
    for comm in Path("/proc").glob("[0-9]*/comm"):
        try:
            if comm.read_bytes().strip() != b"steam":
                continue
            found.setdefault(comm.stat().st_uid, 0)
            found[comm.stat().st_uid] += 1
        except (FileNotFoundError, ProcessLookupError, PermissionError):
            continue
    return found


def enrolled_clients(cfg):
    names = {user.pw_uid: user.pw_name for user in members(cfg)}
    return {
        names[uid]: count
        for uid, count in steam_uids().items()
        if uid in names
    }


def diagnose(cfg, report):
    try:
        clients = enrolled_clients(cfg)
    except (OSError, ValueError) as exc:
        report.warn(f"Cannot inspect concurrent Steam clients: {exc}")
        clients = {}
    others = {name: count for name, count in clients.items() if name != _current_name()}
    if len(clients) > 1:
        listed = ", ".join(sorted(clients))
        report.warn(
            f"Steam is running for multiple enrolled accounts ({listed}); "
            "play is isolated, but only one account should install, update or verify games"
        )
    elif others and os.getuid():
        listed = ", ".join(sorted(others))
        report.warn(
            f"Steam is running for {listed}; avoid shared installs or updates until that client exits"
        )
    try:
        _, busy, _ = depots.inspect(cfg)
    except (OSError, ValueError, TypeError):
        return
    if busy and clients:
        report.warn(
            "A shared title is updating or has leftover download state while Steam is running"
        )


def launch_warning(cfg, warn):
    try:
        clients = enrolled_clients(cfg)
        _, busy, _ = depots.inspect(cfg)
    except (OSError, ValueError, TypeError) as exc:
        warn(f"Cannot check shared-library writers: {exc}")
        return
    others = sorted(name for name in clients if name != _current_name())
    if others:
        warn(
            "Steam is already running for "
            + ", ".join(others)
            + "; concurrent play is supported, concurrent updates are not"
        )
    if busy:
        warn(
            "Shared library has an in-progress or leftover update; "
            "do not start another install or verify until it finishes"
        )


def _current_name():
    if not os.getuid():
        return None
    try:
        import pwd

        return pwd.getpwuid(os.getuid()).pw_name
    except KeyError:
        return None
