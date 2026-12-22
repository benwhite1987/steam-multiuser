import os
import shutil
import subprocess
import tempfile
import unittest
from contextlib import ExitStack
from pathlib import Path

from steam_multiuser.config import PRIVATE, Config
from steam_multiuser.isolation import command


@unittest.skipUnless(shutil.which("bwrap") and os.getuid(), "needs unprivileged Bubblewrap")
class NamespaceTests(unittest.TestCase):
    def test_two_live_views_do_not_modify_host_or_each_other(self):
        with tempfile.TemporaryDirectory() as tmp, ExitStack() as stack:
            cfg = Config(Path(tmp) / "library")
            for name in PRIVATE:
                target = cfg.apps / name
                target.mkdir(mode=0, parents=True)
                stack.callback(target.chmod, 0o700)
            clients = []
            for user in ("alice", "bob"):
                home = Path(tmp) / user
                for name in PRIVATE:
                    (home / name).mkdir(parents=True)
                    (home / name / "identity").write_text(user + "\n")
                cmd = command(
                    cfg,
                    home,
                    [
                        "/bin/bash",
                        "-ec",
                        'read -rt 5; cat "$1/compatdata/identity" "$1/shadercache/identity"',
                        "probe",
                        str(cfg.apps),
                    ],
                )
                clients.append(
                    stack.enter_context(
                        subprocess.Popen(
                            cmd,
                            stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE,
                            stdin=subprocess.PIPE,
                            text=True,
                        )
                    )
                )
            for user, client in zip(("alice", "bob"), clients, strict=True):
                output, err = client.communicate("go\n", timeout=8)
                self.assertEqual(client.returncode, 0, err)
                self.assertEqual(output.splitlines(), [user, user])
            for name in PRIVATE:
                target = cfg.apps / name
                target.chmod(0o700)
                self.assertEqual(list(target.iterdir()), [])
