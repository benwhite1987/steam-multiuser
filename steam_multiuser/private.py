"""Unprivileged, independently owned copies of Steam-managed tool payloads."""

import os
import stat
import subprocess


def owned_directory(path, create=False):
    if create:
        path.mkdir(mode=0o700, exist_ok=True)
    info = path.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o022:
        raise ValueError(f"Expected a user-owned directory not writable by others: {path}")


def copy_verified(source, stage, excludes=()):
    from .transfer import verify

    if os.getuid() == 0:
        raise ValueError("Private tool preparation must run as the gaming account")
    stage.mkdir(mode=0o700)
    # -H preserves links within the new payload, never links to the depot.
    subprocess.run(
        [
            "/usr/bin/rsync",
            "-rltpH",
            "--safe-links",
            "--chmod=Du+rwx,Fu+r,go-w,ug-s",
            *excludes,
            "--",
            f"{source}/",
            f"{stage}/",
        ],
        check=True,
    )
    # No --safe-links on comparison: skipped links must fail verification.
    verify(source, stage, excludes)
