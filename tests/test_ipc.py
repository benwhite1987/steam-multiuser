"""Exercise private IPC with disposable clients, never a production Steam endpoint."""

import json
import os
import select
import shutil
import socket
import subprocess
import sys
import tempfile
import unittest
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import patch

from steam_multiuser import ipc, isolation
from steam_multiuser.config import PRIVATE, Config


class IPCTests(unittest.TestCase):
    def test_launch_rejects_an_existing_host_client_and_forwards_only_to_isolated_one(self):
        with tempfile.TemporaryDirectory(dir=Path.home()) as tmp, ExitStack() as stack:
            root = Path(tmp)
            cfg = Config(root / "library")
            private = root / "Steam/steamapps"
            client = root / "process"
            view = client / "root" / cfg.apps.relative_to("/")
            view.mkdir(parents=True)
            for name in PRIVATE:
                (private / name).mkdir(parents=True)
                (view / name).symlink_to(private / name)
                (cfg.apps / name).mkdir(parents=True, exist_ok=True)
            stack.enter_context(patch("os.getuid", return_value=1001))
            stack.enter_context(patch.object(Config, "gid", os.getegid()))
            stack.enter_context(patch.object(isolation, "current_user"))
            stack.enter_context(patch.object(isolation, "steam_home", return_value=root / "Steam"))
            stack.enter_context(patch.object(isolation, "legacy_hook", return_value=False))
            stack.enter_context(patch.object(ipc, "session_dir", return_value=root / "session"))
            stack.enter_context(patch.object(ipc, "clients", return_value=[client]))
            forward = stack.enter_context(patch.object(ipc, "forward"))
            execute = stack.enter_context(patch("os.execv", side_effect=AssertionError))
            with (
                patch.object(ipc, "isolated", return_value=False),
                self.assertRaisesRegex(ValueError, "private IPC"),
            ):
                isolation.launch(cfg, ["steam://store"])
            forward.assert_not_called()
            with patch.object(ipc, "isolated", return_value=True):
                isolation.launch(cfg, ["steam://store"])
            forward.assert_called_once_with(root / "session", ["steam://store"])
            execute.assert_not_called()

    def test_fresh_launch_keeps_new_library_files_group_writable(self):
        with tempfile.TemporaryDirectory(dir=Path.home()) as tmp, ExitStack() as stack:
            root = Path(tmp)
            cfg = Config(root / "library")
            cfg.apps.mkdir(parents=True)
            (root / "Steam/steamapps").mkdir(parents=True)
            stack.enter_context(patch("os.getuid", return_value=1001))
            stack.enter_context(patch.object(Config, "gid", os.getegid()))
            stack.enter_context(patch.object(isolation, "current_user"))
            stack.enter_context(patch.object(isolation, "steam_home", return_value=root / "Steam"))
            stack.enter_context(patch.object(isolation, "legacy_hook", return_value=False))
            stack.enter_context(patch.object(ipc, "session_dir", return_value=root / "session"))
            stack.enter_context(patch.object(ipc, "clients", return_value=[]))
            for module, name in (
                (isolation.compat, "check_launch"),
                (isolation.writers, "launch_warning"),
                (isolation.proton, "refresh"),
                (isolation.proton, "diagnose"),
                (isolation.runtime, "launch_prefix"),
            ):
                stack.enter_context(patch.object(module, name))
            stack.enter_context(patch.object(isolation.depots, "inspect", return_value=([], [], [])))
            stack.enter_context(patch.object(isolation, "command", return_value=["/bin/true"]))
            masks = []
            stack.enter_context(
                patch("os.execv", side_effect=lambda *_: masks.append(os.umask(0o022)))
            )
            previous = os.umask(0o022)
            try:
                isolation.launch(cfg, [])
            finally:
                os.umask(previous)
            self.assertEqual(masks, [0o002])

    def test_loopback_dns_uses_the_forwarder_and_preserves_search(self):
        options, text = ipc.resolver("search example.test\nnameserver 127.0.0.53\noptions edns0\n")
        self.assertEqual(options, ["--dns-forward", "169.254.1.1", "--dns-host", "127.0.0.53"])
        self.assertEqual(text, "search example.test\nnameserver 169.254.1.1\noptions edns0\n")
        direct = "nameserver 192.0.2.1\n"
        self.assertEqual(ipc.resolver(direct), ([], direct))

    def test_no_host_fallback_when_dependency_is_missing(self):
        with (
            patch.object(ipc, "PASTA", Path("/nonexistent/steam/pasta")),
            patch("os.getuid", return_value=1001),
        ):
            with self.assertRaisesRegex(ValueError, "install passt"):
                ipc.wrap([], [], Path("/unused"))

    def test_same_namespaces_rejected_before_starting_client(self):
        with (
            patch.object(ipc, "serve") as serve,
            self.assertRaisesRegex(ValueError, "setup failed"),
        ):
            ipc.guarded_start(ipc.guard_args("/unused", [])[3:])
        serve.assert_not_called()

    def test_relay_accepts_only_single_steam_uris(self):
        with self.assertRaises(ValueError):
            ipc.guard_args("/unused", ["-master_ipc_name_override", "example"])
        for args in (
            ["-silent"],
            ["steam://store", "another"],
            ["file:///tmp/example"],
            ["steam://open/library\n"],
            ["steam://" + ("a" * ipc.MAX_URI)],
            ["-applaunch"],
            ["-applaunch", "892970", "bad\narg"],
            ["-silent", "-applaunch", "892970"],
            ["-applaunch", "0"],
        ):
            with self.subTest(args=args[0][:20]), self.assertRaises(ValueError):
                ipc.forward(Path("/unused"), args)

    def test_relay_round_trips_applaunch_and_keeps_plain_uris(self):
        uri = ipc.handoff(["steam://rungameid/613100"])
        self.assertEqual(uri, b"steam://rungameid/613100")
        self.assertEqual(ipc._decode_handoff(uri), ["steam://rungameid/613100"])
        args = [
            "-applaunch",
            "892970",
            "--doorstop-enabled",
            "true",
            "--doorstop-target-assembly",
            "/home/player/.local/share/mod.dll",
        ]
        payload = ipc.handoff(args)
        self.assertTrue(payload.startswith(ipc.HANDOFF))
        self.assertEqual(ipc._decode_handoff(payload), args)
        self.assertIsNone(ipc._decode_handoff(b"SMU1\0-applaunch\x00892970\x00bad\narg"))

    def test_relay_checks_peer_identity(self):
        peer, other = socket.socketpair(socket.AF_UNIX, socket.SOCK_SEQPACKET)
        with peer, other:
            self.assertTrue(ipc._same_user(peer))
            with patch("os.getuid", return_value=os.getuid() + 1):
                self.assertFalse(ipc._same_user(peer))

    def test_session_directory_must_be_owned_and_private(self):
        with (
            tempfile.TemporaryDirectory(dir=Path.home()) as tmp,
            patch.dict(os.environ, {"XDG_RUNTIME_DIR": tmp}),
        ):
            self.assertEqual(ipc.session_dir(), Path(tmp) / "steam-multiuser")
            Path(tmp).chmod(0o755)
            with self.assertRaises(ValueError):
                ipc.session_dir()


@unittest.skipUnless(
    os.getuid()
    and shutil.which("bwrap")
    and ipc.PASTA.exists()
    and os.access("/dev/net/tun", os.R_OK | os.W_OK),
    "needs unprivileged Bubblewrap, pasta and a TUN device",
)
class IPCLiveTests(unittest.TestCase):
    # A shared test UID with two separate simulated runtime directories. These
    # processes bind the same port only after guarded_start verifies isolation.
    CLIENT = """#!/usr/bin/python3 -IB
import json,os,socket,sys
from pathlib import Path
if sys.argv[1].startswith("steam://"):
    print(json.dumps(dict(uri=sys.argv[1],net=os.stat("/proc/self/ns/net").st_ino)),flush=True)
    sys.exit(0)
if sys.argv[1] == "-applaunch":
    print(json.dumps(dict(args=sys.argv[1:],net=os.stat("/proc/self/ns/net").st_ino)),flush=True)
    sys.exit(0)
label=sys.argv[1]
listener=socket.socket()
listener.bind(("127.0.0.1",57343))
listener.listen(1)
abstract=socket.socket(socket.AF_UNIX)
abstract.bind("\\0steam-multiuser-disposable")
for path in ("/tmp","/dev/shm"):
    with (Path(path)/"steam-multiuser-disposable").open("x") as f:
        f.write(label)
print(json.dumps(dict(pid=os.getpid(),uid=os.getuid(),gid=os.getgid(),
    net=os.stat("/proc/self/ns/net").st_ino,ipc=os.stat("/proc/self/ns/ipc").st_ino,
    tmp=os.stat("/tmp").st_dev,shm=os.stat("/dev/shm").st_dev)),flush=True)
sys.stdin.readline()
assert all((Path(p)/"steam-multiuser-disposable").read_text()==label for p in ("/tmp","/dev/shm"))
"""

    def read_event(self, child):
        self.assertTrue(
            select.select([child.stdout], [], [], 10)[0], "timeout starting test client"
        )
        line = child.stdout.readline()
        if not line:
            err = child.communicate(timeout=5)[1].strip() or "test client produced no output"
            self.fail(err.replace("\n", " | "))
        return json.loads(line)

    def test_independent_loopbacks_shared_memory_temp_and_same_user_uri(self):
        with tempfile.TemporaryDirectory(dir=Path.home()) as tmp, ExitStack() as stack:
            base = Path(tmp)
            cfg = Config(base / "library")
            for name in PRIVATE:
                (cfg.apps / name).mkdir(parents=True)
            client = base / "disposable"
            client.write_text(self.CLIENT)
            client.chmod(0o700)
            instances = []
            for label in ("alice", "bob"):
                directory = base / label
                for name in PRIVATE:
                    (directory / name).mkdir(parents=True, mode=0o700)
                control = directory / "session"
                # Replace only the inner test process, not the namespace or guard.
                args = ipc.guard_args(control, [label])
                bootstrap = (
                    "import sys;sys.path.insert(0,sys.argv[1]);from steam_multiuser import ipc;"
                    "ipc.STEAM=sys.argv[2];sys.exit(ipc.guarded_start(sys.argv[3:]))"
                )
                inner = [
                    sys.executable,
                    "-IB",
                    "-c",
                    bootstrap,
                    str(Path(ipc.__file__).resolve().parents[1]),
                    str(client),
                    *args[3:],
                ]
                cmd = isolation.command(cfg, directory, inner, session=control)
                for flag in ("-t", "-u", "-T", "-U"):
                    self.assertEqual(cmd[cmd.index(flag) + 1], "none")
                child = stack.enter_context(
                    subprocess.Popen(
                        cmd,
                        stdin=subprocess.PIPE,
                        stdout=subprocess.PIPE,
                        stderr=subprocess.PIPE,
                        text=True,
                    )
                )
                event = self.read_event(child)
                self.assertEqual((event["uid"], event["gid"]), (os.getuid(), os.getgid()))
                self.assertTrue(ipc.isolated(Path("/proc") / str(event["pid"])))
                self.assertTrue(ipc.listener_ready(Path("/proc") / str(event["pid"])))
                instances.append((child, control, event))
            for name in ("net", "ipc", "tmp", "shm"):
                self.assertNotEqual(instances[0][2][name], instances[1][2][name])
            for child, control, event in instances:
                ipc.forward(control, ["steam://open/library"])
                self.assertEqual(
                    self.read_event(child), {"uri": "steam://open/library", "net": event["net"]}
                )
                ipc.forward(control, ["-applaunch", "892970", "--doorstop-enabled", "true"])
                self.assertEqual(
                    self.read_event(child),
                    {
                        "args": ["-applaunch", "892970", "--doorstop-enabled", "true"],
                        "net": event["net"],
                    },
                )
                output, err = child.communicate("exit\n", timeout=8)
                self.assertEqual(child.returncode, 0, output + err)
                self.assertFalse((control / ipc.RELAY).exists())
