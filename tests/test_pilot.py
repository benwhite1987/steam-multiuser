"""Test the opt-in v1 pilot with fixture files and simulated mount operations."""

import hashlib
import importlib.util
import unittest
from pathlib import Path
from subprocess import CalledProcessError
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch


class PilotTests(unittest.TestCase):
    def setUp(self):
        spec = importlib.util.spec_from_file_location(
            "pilot", Path(__file__).resolve().parents[1] / "tools/legacy-pilot.py"
        )
        self.p = p = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(p)
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        p.PAM = root / "system-login"
        p.CONFIG = root / "steam-multiuser.conf"
        self.base = b"session required pam_env.so\n"
        p.PAM.write_bytes(self.base + p.HOOK)
        p.STATE = root / "state"
        p.STATE.mkdir()
        p.HELPERS = []
        self.home = root / "home"
        self.source = self.home / ".local/share/Steam/steamapps/compatdata"
        self.source.mkdir(parents=True)
        self.hidden = root / "compatdata"
        self.hidden.mkdir()
        p.TARGET = self.source
        p.packaged_login = lambda: hashlib.sha256(self.base).hexdigest()
        p.mount_count = lambda: int(p.TARGET == self.source)
        p.offline = lambda: None
        p.probe = lambda: None
        p.identity = lambda path: [1, path.stat().st_ino, 1001 if path == self.source else 0]
        p.pwd = SimpleNamespace(getpwuid=lambda uid: SimpleNamespace(pw_dir=str(self.home)))
        # Use a mock for system mounts even when running the tests as an admin.
        p.subprocess = SimpleNamespace(run=self.mount)

    def mount(self, argv, check):
        self.assertTrue(check)
        if argv[0] == "/usr/bin/umount":
            self.assertEqual(argv[1], "--internal-only")
            self.p.TARGET = self.hidden
        else:
            self.assertEqual(argv[:2], ["/usr/bin/mount", "--bind"])
            self.p.TARGET = self.source

    def test_busy_mount_restores_original_pam(self):
        with patch.object(self.p.subprocess, "run", side_effect=CalledProcessError(32, "umount")):
            with self.assertRaises(CalledProcessError):
                self.p.transition(True)
        self.assertEqual(self.p.PAM.read_bytes(), self.base + self.p.HOOK)
        self.assertEqual(self.p.mount_count(), 1)

    def test_unexpected_underlying_data_triggers_restore(self):
        (self.hidden / "keep").write_text("prefix")
        with self.assertRaises(ValueError):
            self.p.transition(True)
        self.assertEqual((self.hidden / "keep").read_text(), "prefix")
        self.assertEqual(self.p.PAM.read_bytes(), self.base + self.p.HOOK)
        self.assertEqual(self.p.mount_count(), 1)

    def test_restore_retains_unrelated_configuration(self):
        with self.assertRaises(ValueError):
            self.p.stripped(self.base + self.p.HOOK + b"# local\n")
        self.p.PAM.write_bytes(self.base + self.p.HOOK)
        with patch.object(self.p, "check_underlying"):
            self.p.transition(True)
        self.assertEqual(self.p.PAM.read_bytes(), self.base)
        self.assertEqual(self.p.mount_count(), 0)
        self.p.restore(next(self.p.STATE.iterdir()))
        self.assertEqual(self.p.PAM.read_bytes(), self.base + self.p.HOOK)
        self.assertEqual(self.p.mount_count(), 1)
