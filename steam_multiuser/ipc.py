"""Rootless Steam session boundary. Also runs as the in-namespace URI relay."""

import fcntl
import ipaddress
import os
import re
import selectors
import socket
import stat
import struct
import subprocess
import sys
import tempfile
from pathlib import Path

PASTA = Path("/usr/bin/pasta")
STEAM = "/usr/bin/steam"
STEAM_PORT = 57343
MAX_URI = 8192
MAX_HANDOFF = 16384
MAX_ARGS = 32
MAX_ARG = 4096
HANDOFF = b"SMU1\0"
RELAY = "launch.sock"


def namespace(name, proc=Path("/proc/self")):
    return (proc / "ns" / name).stat().st_ino


def isolated(proc):
    return all(namespace(key, proc) != namespace(key) for key in ("net", "ipc")) and all(
        not (proc / "root" / path).samefile(Path("/") / path) for path in ("tmp", "dev/shm")
    )


def clients():
    """Only inspect instances owned by the caller, never other accounts' IPC."""
    for comm in Path("/proc").glob("[0-9]*/comm"):
        try:
            if comm.stat().st_uid == os.getuid() and comm.read_bytes().strip() == b"steam":
                yield comm.parent
        except (FileNotFoundError, ProcessLookupError):
            continue


def listener_ready(proc):
    """Check only the private IPv4 Steam endpoint, without connecting to it."""
    address = f"0100007F:{STEAM_PORT:04X}"
    with (proc / "net/tcp").open(encoding="ascii") as table:
        for line in table:
            fields = line.split()
            if len(fields) > 7 and fields[1] == address and fields[3] == "0A":
                return fields[7] == str(os.getuid())
    return False


def diagnose(report):
    from . import ui

    if not os.access(PASTA, os.X_OK):
        report.fail("Private Steam networking requires /usr/bin/pasta (package: passt)")
    if not os.access("/dev/net/tun", os.R_OK | os.W_OK):
        report.fail("Private Steam networking requires access to /dev/net/tun")
    if not os.getuid():
        return
    try:
        directory = session_dir()
        active = {}
        for proc in clients():
            try:
                if not isolated(proc):
                    report.fail(
                        "Steam outside the managed IPC session; exit completely and restart via --launch"
                    )
                    return
                net = namespace("net", proc)
                if net not in active:
                    active[net] = listener_ready(proc)
            except (FileNotFoundError, ProcessLookupError):
                continue
        if not active:
            ui.info("Steam IPC: no client running for this user")
        elif len(active) != 1 or not (directory / RELAY).is_socket():
            report.fail("Steam IPC session mismatch; exit completely and restart via --launch")
        elif not all(active.values()):
            report.fail(
                "Private Steam IPC listener not ready; wait for startup or restart before playing"
            )
        else:
            ui.passed(
                f"Steam IPC: private 127.0.0.1:{STEAM_PORT} ready; isolated IPC, /tmp and /dev/shm"
            )
    except (OSError, ValueError) as exc:
        report.fail(f"Cannot verify Steam IPC isolation: {exc}")


def _directory(path):
    st = path.lstat()
    if (
        not stat.S_ISDIR(st.st_mode)
        or st.st_uid != os.getuid()
        or st.st_mode & 0o077
        or path.resolve(strict=True) != path
    ):
        raise ValueError(f"Need a private, user-owned runtime directory: {path}")


def session_dir():
    root = Path(os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}")
    if not root.is_absolute() or root.is_relative_to("/tmp") or root.is_relative_to("/dev/shm"):
        raise ValueError("XDG_RUNTIME_DIR must be outside /tmp and /dev/shm")
    _directory(root)
    return root / "steam-multiuser"


def resolver(text):
    """Preserve network DNS and search domains. A host stub isn't in our loopback."""
    options = []
    lines = []
    mapped = set()
    for line in text.splitlines(keepends=True):
        parts = line.split()
        if len(parts) >= 2 and parts[0] == "nameserver":
            ip = ipaddress.ip_address(parts[1])
            if ip.is_loopback:
                if ip.version in mapped:
                    continue
                mapped.add(ip.version)
                alias = "169.254.1.1" if ip.version == 4 else "fd00::53"
                options.extend(["--dns-forward", alias, "--dns-host", str(ip)])
                line = f"nameserver {alias}\n"
        lines.append(line)
    return options, "".join(lines)


def _resolv_args(directory):
    path = Path("/etc/resolv.conf")
    if not path.is_file():
        return [], []
    options, data = resolver(path.read_text())
    if not options:
        return [], []
    dest = directory / "resolv.conf"
    with tempfile.TemporaryDirectory(dir=directory) as stage:
        temporary = Path(stage) / "resolv.conf"
        temporary.write_text(data)
        os.replace(temporary, dest)
    return options, ["--ro-bind", str(dest), str(path.resolve(strict=True))]


def wrap(bubblewrap, child, directory):
    """Put the whole client tree behind its own loopback, not just the game."""
    if os.getuid() == 0:
        raise ValueError("Run Steam as the gaming account")
    if not os.access(PASTA, os.X_OK):
        raise ValueError("Private Steam networking needs /usr/bin/pasta (install passt)")
    directory.mkdir(mode=0o700, exist_ok=True)
    _directory(directory)
    dns, mounts = _resolv_args(directory)
    # pasta maps the invoking user to namespace root. Remap back to the
    # desktop UID/GID in Bubblewrap so Steam, XDG and the user bus agree.
    net = [
        str(PASTA),
        "--foreground",
        "--config-net",
        "--no-pidns",
        "--no-map-gw",
        "-t",
        "none",
        "-u",
        "none",
        "-T",
        "none",
        "-U",
        "none",
        *dns,
        "--",
    ]
    private = [
        "--unshare-user",
        "--uid",
        str(os.getuid()),
        "--gid",
        str(os.getgid()),
        "--unshare-ipc",
        "--perms",
        "1777",
        "--tmpfs",
        "/dev/shm",
        "--perms",
        "1777",
        "--tmpfs",
        "/tmp",
        "--ro-bind-try",
        "/tmp/.X11-unix",
        "/tmp/.X11-unix",
        "--setenv",
        "TMPDIR",
        "/tmp",
        "--setenv",
        "TMP",
        "/tmp",
        "--setenv",
        "TEMP",
        "/tmp",
        "--unsetenv",
        "steam_master_ipc_name_override",
        "--unsetenv",
        "Steam3Master",
        "--setenv",
        "QT_X11_NO_MITSHM",
        "1",
        "--setenv",
        "SDL_VIDEO_X11_NOMITSHM",
        "1",
    ]
    auth = os.environ.get("XAUTHORITY")
    if auth and Path(auth).is_relative_to("/tmp"):
        path = Path(auth)
        if (
            path.resolve(strict=True) != path
            or not path.is_file()
            or path.stat().st_uid != os.getuid()
        ):
            raise ValueError("Expected a user-owned X11 authorization file")
        mounts.extend(["--ro-bind", auth, auth])
    return [*net, *bubblewrap, *private, *mounts, "--", *child]


def guard_args(directory, args):
    if any(arg.lower().lstrip("-").split("=", 1)[0] == "master_ipc_name_override" for arg in args):
        raise ValueError("Do not override Steam IPC in an isolated launch")
    return [
        "/usr/bin/python3",
        "-IB",
        str(Path(__file__).resolve()),
        str(directory),
        str(os.getuid()),
        str(os.getgid()),
        str(namespace("net")),
        str(namespace("ipc")),
        *args,
    ]


def _same_user(sock):
    cred = sock.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, struct.calcsize("3i"))
    return struct.unpack("3i", cred)[1] == os.getuid()


def _valid_uri(uri):
    return len(uri) <= MAX_URI and re.fullmatch(rb"steam(?:link)?://[!-~]+", uri) is not None


def _applaunch_payload(args):
    """Accept only -applaunch APPID and the game arguments that follow it."""
    if not 2 <= len(args) <= MAX_ARGS or args[0] != "-applaunch":
        return None
    if re.fullmatch(r"[1-9][0-9]{0,9}", args[1]) is None:
        return None
    encoded = []
    for arg in args:
        if (
            not arg
            or len(arg) > MAX_ARG
            or any(ord(char) < 32 or ord(char) == 127 for char in arg)
        ):
            return None
        try:
            encoded.append(arg.encode("utf-8"))
        except UnicodeEncodeError:
            return None
    payload = HANDOFF + b"\0".join(encoded)
    if len(payload) > MAX_HANDOFF:
        return None
    return payload


def handoff(args):
    """Encode one URI or one validated -applaunch request for the private relay."""
    if len(args) == 1:
        try:
            uri = args[0].encode("ascii")
        except UnicodeEncodeError:
            uri = b""
        if _valid_uri(uri):
            return uri
    payload = _applaunch_payload(args)
    if payload is not None:
        return payload
    raise ValueError(
        "Running Steam accepts one steam:// URI or -applaunch APPID; exit to change launch options"
    )


def _decode_handoff(message):
    if _valid_uri(message):
        return [message.decode("ascii")]
    if not message.startswith(HANDOFF) or len(message) > MAX_HANDOFF:
        return None
    try:
        args = [part.decode("utf-8") for part in message[len(HANDOFF) :].split(b"\0")]
    except UnicodeDecodeError:
        return None
    if _applaunch_payload(args) != message:
        return None
    return args


def forward(directory, args):
    """Only hand Steam links to the already isolated client of this Linux user."""
    if not args:
        print("Steam is already running in a private session.")
        return
    payload = handoff(args)
    _directory(directory)
    with socket.socket(socket.AF_UNIX, socket.SOCK_SEQPACKET) as sock:
        sock.settimeout(3)
        sock.connect(str(directory / RELAY))
        if not _same_user(sock):
            raise ValueError("Unexpected Steam relay owner")
        sock.sendall(payload)
        if sock.recv(16) != b"OK":
            raise ValueError("Steam URI handoff failed")


def _relay(server, client):
    # No shell, arbitrary commands, or Steam credentials cross this socket.
    # The normal Steam CLI handles a URI or -applaunch inside its namespace.
    process = None
    with server.accept()[0] as request:
        request.settimeout(2)
        try:
            if not _same_user(request):
                return
            args = _decode_handoff(request.recv(MAX_HANDOFF + 1))
            if args is None or client.poll() is not None:
                return
            process = subprocess.Popen([STEAM, *args], stdin=subprocess.DEVNULL)
            request.sendall(b"OK")
        except OSError:
            pass
    return process


def serve(directory, args):
    """One relay per UID. Its socket and namespace live only as long as Steam."""
    _directory(directory)
    lock = os.open(directory, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    address = directory / RELAY
    try:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise ValueError("Another Steam launch is already in progress") from None
        if address.exists() or address.is_symlink():
            if not stat.S_ISSOCK(address.lstat().st_mode):
                raise ValueError("Unexpected file at Steam relay path")
            address.unlink()
        with socket.socket(socket.AF_UNIX, socket.SOCK_SEQPACKET) as server:
            server.bind(str(address))
            try:
                address.chmod(0o600)
                server.listen(4)
                with subprocess.Popen([STEAM, *args]) as client:
                    with selectors.DefaultSelector() as poller:
                        try:
                            poller.register(server, selectors.EVENT_READ)
                            poller.register(os.pidfd_open(client.pid), selectors.EVENT_READ, client)
                            while client.poll() is None:
                                for event, _ in poller.select():
                                    if event.fileobj is server:
                                        forwarded = _relay(server, client)
                                        if forwarded is not None:
                                            poller.register(
                                                os.pidfd_open(forwarded.pid),
                                                selectors.EVENT_READ,
                                                forwarded,
                                            )
                                    else:
                                        event.data.wait()
                                        poller.unregister(event.fd)
                                        os.close(event.fd)
                            return client.wait()
                        finally:
                            for event in list(poller.get_map().values()):
                                if event.fileobj is not server:
                                    os.close(event.fd)
            finally:
                address.unlink(missing_ok=True)
    finally:
        os.close(lock)


def guarded_start(argv):
    directory = Path(argv[0])
    uid, gid, parent_net, parent_ipc = map(int, argv[1:5])
    if (
        not uid
        or uid != os.getuid()
        or gid != os.getgid()
        or namespace("net") == parent_net
        or namespace("ipc") == parent_ipc
    ):
        raise ValueError(
            "Private network, IPC or desktop identity setup failed; not launching Steam"
        )
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", STEAM_PORT))
    return serve(directory, argv[5:])


if __name__ == "__main__":
    try:
        sys.exit(guarded_start(sys.argv[1:]))
    except (OSError, ValueError) as exc:
        print(f"steam-multiuser: {exc}", file=sys.stderr)
        sys.exit(2)
