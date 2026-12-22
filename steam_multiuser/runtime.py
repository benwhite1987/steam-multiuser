"""Private pressure-vessel platforms and staging areas, leaving Steam's depots intact."""

import fcntl
import hashlib
import os
import re
import shlex
import stat
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path

from . import metadata, ui
from .private import copy_verified, owned_directory

# Scout's container entry point delegates to Soldier.
RUNTIMES = {
    "1391110": ("SteamLinuxRuntime_soldier", "soldier"),
    "1628350": ("SteamLinuxRuntime_sniper", "sniper"),
    "4183110": ("SteamLinuxRuntime_4", "steamrt4"),
}
UNRUNTIME = "bin/pressure-vessel-unruntime"
PREPARATION_ERRORS = (OSError, ValueError, RuntimeError, subprocess.CalledProcessError)


@dataclass(frozen=True)
class Runtime:
    appid: str
    depot: Path
    platform: str
    revision: str
    cache: Path

    @property
    def source(self):
        return self.depot / self.platform

    @property
    def base(self):
        return self.cache / self.revision

    @property
    def work(self):
        return self.cache / "var"


def installed(cfg):
    return [key for key in RUNTIMES if (cfg.apps / f"appmanifest_{key}.acf").is_file()]


def discover(cfg, home, appid):
    if appid not in RUNTIMES:
        raise ValueError(f"Unsupported Steam Linux Runtime AppID: {appid!r}")
    directory, suite = RUNTIMES[appid]
    record = metadata.manifest(cfg.apps / f"appmanifest_{appid}.acf")
    build = record.get("buildid")
    if record.get("StateFlags") != "4" or not isinstance(build, str) or not build.isdecimal():
        raise ValueError(f"{suite} has an incomplete update")
    depot = cfg.apps / "common" / directory
    if record["installdir"] != directory or depot.resolve(strict=True) != depot:
        raise ValueError(f"Unexpected installation directory for {suite}")
    # An updated depot can contain many obsolete platform trees. Read the
    # active name as data, never source or evaluate the shared run script.
    run = metadata.read_regular(depot / "run")
    names = re.findall(rf"^dir=({suite}_platform_[0-9.]+)$", run.decode(), re.M)
    if (
        len(names) != 1
        or b"PRESSURE_VESSEL_PREFIX" not in run
        or not os.access(depot / "pressure-vessel" / UNRUNTIME, os.X_OK)
    ):
        raise ValueError(f"Unsupported {suite} runtime entry point")
    platform = names[0]
    source = depot / platform
    files = source / "files"
    if files.resolve(strict=True) != files or not files.is_dir():
        raise ValueError(f"Invalid runtime files directory: {files}")
    fingerprint = hashlib.sha256(run + metadata.read_regular(source / "usr-mtree.txt.gz"))
    revision = f"{build}-{fingerprint.hexdigest()[:16]}"
    cache = home.resolve(strict=True) / ".steam-multiuser" / "runtimes" / appid
    if cache.is_relative_to(cfg.library):
        raise ValueError("Private runtime storage overlaps the shared library")
    return Runtime(appid, depot, platform, revision, cache)


def _validate(rt, base):
    for folder in (base, base / rt.platform, base / rt.platform / "files", rt.work):
        owned_directory(folder)
    if metadata.read_regular(base / rt.platform / "usr-mtree.txt.gz") != metadata.read_regular(
        rt.source / "usr-mtree.txt.gz"
    ):
        raise ValueError(f"Private {rt.platform} metadata mismatch")
    if (base / rt.platform).stat().st_dev != rt.work.stat().st_dev:
        raise ValueError("Private runtime and work directory must be on the same filesystem")


def _probe(rt, base):
    # Two bind mounts can have equal st_dev and still reject link(2). Exercise
    # an actual link inside the cache, never with the shared or game files.
    with tempfile.TemporaryDirectory(dir=rt.work) as tmp:
        source = base / rt.platform / "usr-mtree.txt.gz"
        if source.lstat().st_uid != os.getuid():
            raise ValueError(f"Unexpected private runtime owner: {source}")
        os.link(source, Path(tmp) / "probe", follow_symlinks=False)


def prepare(cfg, home, appid, *, preview=False):
    from .transfer import space, tree_size

    if not os.getuid():
        raise ValueError("Prepare the runtime as the gaming account, without sudo")
    rt = discover(cfg, home, appid)
    owned_directory(home.resolve())
    folders = (rt.cache.parent.parent, rt.cache.parent, rt.cache, rt.work)
    for folder in folders:
        if folder.exists() or folder.is_symlink():
            owned_directory(folder)
    if rt.base.exists() or rt.base.is_symlink():
        _validate(rt, rt.base)
        if not preview:
            _probe(rt, rt.base)
        return rt
    required = tree_size(rt.source)
    space(rt.cache if rt.cache.exists() else home, required)
    ui.step(f"Prepare {rt.platform}: {required:,} bytes under {rt.cache}", preview, flush=True)
    if preview:
        return rt
    for folder in folders:
        owned_directory(folder, create=True)
    fd = os.open(rt.cache, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        if not rt.base.exists():
            with tempfile.TemporaryDirectory(dir=rt.cache) as tmp:
                stage = Path(tmp) / "revision"
                stage.mkdir(mode=0o700)
                copy_verified(rt.source, stage / rt.platform)
                _validate(rt, stage)
                _probe(rt, stage)
                if discover(cfg, home, appid) != rt:
                    raise ValueError(f"{rt.platform} changed during copying; retry after updates")
                stage.rename(rt.base)
        else:
            _validate(rt, rt.base)
            _probe(rt, rt.base)
    finally:
        os.close(fd)
    return rt


def _dispatcher(runtimes):
    # Valve's generated run script sets RUNTIME_BASE itself and passes
    # --variable-dir as argv[1]. Use its prefix override to change only those
    # two inputs. Forward every other argument to the original Valve binary.
    cases = []
    for rt in runtimes:
        cases.append(f"""    {shlex.quote(str(rt.source))})
        private={shlex.quote(str(rt.base))}
        work={shlex.quote(str(rt.work))}
        ;;""")
    return (
        """#!/bin/sh
set -eu
base=${PRESSURE_VESSEL_RUNTIME_BASE:?missing runtime base}
private=
case "$base/${PRESSURE_VESSEL_RUNTIME-}" in
"""
        + "\n".join(cases)
        + """
esac
if [ -n "$private" ] && [ "${1-}" = "--variable-dir=$base/var" ]; then
    shift
    export PRESSURE_VESSEL_RUNTIME_BASE="$private"
    set -- "--variable-dir=$work" "$@"
fi
exec "$base/pressure-vessel/bin/pressure-vessel-unruntime" "$@"
"""
    )


def dispatch_prefix(runtimes):
    """Publish an immutable, per-generation routing table for this Steam session."""
    script = _dispatcher(runtimes).encode()
    name = "dispatch-" + hashlib.sha256(script).hexdigest()[:16]
    parent = runtimes[0].cache.parent
    prefix = parent / name
    helper = prefix / UNRUNTIME
    if not prefix.exists():
        with tempfile.TemporaryDirectory(dir=parent) as tmp:
            stage = Path(tmp) / "prefix"
            stage.mkdir(mode=0o700)
            program = stage / UNRUNTIME
            program.parent.mkdir(mode=0o700)
            program.write_bytes(script)
            program.chmod(0o700)
            if not prefix.exists():
                stage.rename(prefix)
    owned_directory(prefix)
    owned_directory(helper.parent)
    if metadata.read_regular(helper) != script or not os.access(helper, os.X_OK):
        raise ValueError(f"Invalid runtime dispatcher: {helper}")
    return prefix


def launch_prefix(cfg, home, warn):
    if os.environ.get("PRESSURE_VESSEL_PREFIX") or os.environ.get("PRESSURE_VESSEL_VARIABLE_DIR"):
        warn("Using existing pressure-vessel overrides; private runtime routing disabled")
        return None
    ready = []
    for appid in installed(cfg):
        try:
            ready.append(prepare(cfg, home, appid))
        except PREPARATION_ERRORS as exc:
            warn(f"Using stock Steam runtime {appid}: {exc}")
    if ready:
        try:
            return dispatch_prefix(ready)
        except PREPARATION_ERRORS as exc:
            warn(f"Using stock Steam launchers; cannot prepare private runtime routing: {exc}")
    return None


def link_risks(files):
    """Count likely protected-hardlink denials without creating anything."""
    count = total = 0
    pending = [files]
    while pending:
        for item in pending.pop().iterdir():
            info = item.lstat()
            if stat.S_ISDIR(info.st_mode):
                pending.append(item)
            elif stat.S_ISREG(info.st_mode):
                total += 1
                if info.st_uid != os.getuid() and (
                    info.st_mode & stat.S_ISUID
                    or (info.st_mode & stat.S_ISGID and info.st_mode & stat.S_IXGRP)
                    or not os.access(item, os.R_OK | os.W_OK)
                ):
                    count += 1
    return count, total


def diagnose(cfg, home, report):
    ids = installed(cfg)
    if not ids:
        return
    if os.environ.get("PRESSURE_VESSEL_PREFIX") or os.environ.get("PRESSURE_VESSEL_VARIABLE_DIR"):
        report.warn(
            "Custom pressure-vessel environment takes precedence over private runtime routing"
        )
    protection = Path("/proc/sys/fs/protected_hardlinks")
    if protection.is_file():
        ui.info(f"Kernel hard-link protection: {protection.read_text().strip()}")
    for appid in ids:
        try:
            rt = discover(cfg, home, appid)
            blocked, total = link_risks(rt.source / "files")
            summary = f"{rt.depot.name}: {blocked}/{total} shared files at hard-link risk"
            if not rt.base.exists():
                report.warn(f"{summary}; private copy pending (--prepare-runtime {appid})")
                continue
            _validate(rt, rt.base)
            private, private_total = link_risks(rt.base / rt.platform / "files")
            if private_total != total:
                report.fail(f"{summary}; private file count mismatch ({private_total}/{total})")
            elif private:
                report.fail(f"{summary}; {private} private files also at risk")
            else:
                ui.passed(f"{summary}; private platform ready, 0 at risk")
        except PREPARATION_ERRORS as exc:
            report.warn(f"Steam Linux Runtime {appid}: {exc}")
