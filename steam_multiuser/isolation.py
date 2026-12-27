"""Private Steam filesystem, IPC and network namespaces. No global mounts."""

import os
import sys

from . import compat, depots, ipc, proton, runtime, ui, writers
from .config import PRIVATE, current_user, mountpoints, steam_home
from .diagnostics import legacy_hook


def command(cfg, private, child, *, runtime_prefix=None, session=None):
    cmd = ["/usr/bin/bwrap", "--dev-bind", "/", "/"]
    if runtime_prefix is not None:
        cmd.extend(["--setenv", "PRESSURE_VESSEL_PREFIX", str(runtime_prefix)])
    for name in PRIVATE:
        source, target = private / name, cfg.apps / name
        if (
            not target.is_dir()
            or target.is_symlink()
            or not source.is_dir()
            or source.is_symlink()
            or source.stat().st_uid != os.getuid()
            or source.samefile(target)
        ):
            raise ValueError(f"Invalid private directory or mount target for {name}")
        cmd.extend(["--bind", str(source), str(target)])
    if session is not None:
        return ipc.wrap(cmd, child, session)
    return cmd + ["--", *child]


def launch(cfg, args):
    if os.getuid() == 0:
        raise ValueError("Launch Steam as the gaming user, not root")
    if cfg.gid not in {*os.getgroups(), os.getgid()}:
        raise ValueError(f"Group {cfg.group} is not active for this session")
    if legacy_hook() or any(cfg.apps / name in mountpoints() for name in PRIVATE):
        raise ValueError(
            "Legacy hook or existing mount detected; complete the isolation transition first"
        )
    if cfg.apps.resolve(strict=True) != cfg.apps:
        raise ValueError("The shared library must not be a symlink")
    private = steam_home(current_user()) / "steamapps"
    if not private.is_dir():
        raise ValueError("Initialize the user's native Steam installation first")
    session = ipc.session_dir()
    if any(
        path.is_relative_to(root)
        for path in (private.resolve(), cfg.apps)
        for root in ("/tmp", "/dev/shm")
    ):
        raise ValueError("Steam and the library must be outside private temporary mount points")
    for name in PRIVATE:
        (private / name).mkdir(mode=0o700, exist_ok=True)
    # A second Steam invocation can forward its URI to an existing, non-isolated
    # client. Do not claim the new view protects that client.
    running = False
    for proc in ipc.clients():
        try:
            if not ipc.isolated(proc):
                raise ValueError("Exit Steam completely and relaunch with --launch for private IPC")
            root = proc / "root" / cfg.apps.relative_to("/")
            if not all((root / name).samefile(private / name) for name in PRIVATE):
                raise ValueError("Exit the existing non-isolated Steam client first")
            running = True
        except (FileNotFoundError, ProcessLookupError):
            if proc.exists():
                raise ValueError(
                    "Cannot verify the running Steam session; close it first"
                ) from None
    # Also guard URI forwarding to an already-open client with a stale mapping.
    compat.check_launch(private.parent)
    if running:
        return ipc.forward(session, args)

    def warn(message):
        ui.warn(message, stream=sys.stderr)

    writers.launch_warning(cfg, warn)
    try:
        damaged, _, _ = depots.inspect(cfg)
    except (OSError, ValueError, TypeError) as exc:
        warn(f"Cannot inspect shared depot state: {exc}")
        damaged = []
    for item in damaged:
        warn(
            f"{item['name']} ({item['appid']}) has 0 installed depots; "
            "verify or reinstall it from one idle Steam client"
        )

    child = ipc.guard_args(session, args)
    proton.refresh(cfg, private.parent, warn)
    proton.diagnose(cfg, private.parent, warn, launching=True)
    runtime_prefix = runtime.launch_prefix(cfg, private.parent, warn)
    cmd = command(cfg, private, child, runtime_prefix=runtime_prefix, session=session)
    # Steam strips inherited ACLs; keep new shared library files group-writable.
    os.umask(0o002)
    os.execv(cmd[0], cmd)
