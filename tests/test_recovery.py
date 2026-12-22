import hashlib
import importlib.util
import os
import tempfile
import unittest
from pathlib import Path

from steam_multiuser import metadata


class RecoveryTests(unittest.TestCase):
    def setUp(self):
        spec = importlib.util.spec_from_file_location(
            "rescue", Path(__file__).resolve().parents[1] / "tools/recover-kcd.py"
        )
        self.rescue = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.rescue)
        self.rescue.offline = lambda: None
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name).resolve()
        self.home = root / "Steam"
        self.backups = root / "Backups/steam-multiuser"
        userdata = self.home / "userdata/123/379430"
        self.index = userdata / "remotecache.vdf"
        self.source = userdata / "ac/WinSavedGames/kingdomcome/saves"
        self.active = self.home / (
            "steamapps/compatdata/379430/pfx/drive_c/users/steamuser/Saved Games/kingdomcome/saves"
        )
        self.active.mkdir(parents=True)
        rows = {}
        for n in (0, 1):
            path = self.source / f"playline{n}/slot.whs"
            path.parent.mkdir(parents=True)
            content = f"save-{n}".encode()
            path.write_bytes(content)
            rows[f"kingdomcome/saves/playline{n}/slot.whs"] = {
                "root": "9",
                "size": str(len(content)),
                "syncstate": "1",
                "persiststate": "0",
                "sha": hashlib.sha1(content).hexdigest(),
            }
        self.index.write_text(metadata.serialize({"379430": rows}))

    def run_recovery(self, apply=True):
        return self.rescue.recover(self.home, self.backups, apply=apply, expected=2)

    def test_verified_independent_backup_and_no_overwrites(self):
        before = self.index.read_bytes()
        self.run_recovery(False)
        self.assertFalse(self.backups.exists())
        backup = self.run_recovery()
        for rel in ("playline0/slot.whs", "playline1/slot.whs"):
            paths = [folder / rel for folder in (self.source, backup / "saves", self.active)]
            self.assertEqual(len({f.read_bytes() for f in paths}), 1)
            self.assertEqual(len({f.stat().st_ino for f in paths}), 3)
            self.assertEqual(len({f.stat().st_mtime_ns for f in paths}), 1)
        self.assertEqual(self.index.read_bytes(), before)
        self.assertEqual((backup / self.index.name).read_bytes(), before)
        self.assertIsNone(self.run_recovery())
        self.assertEqual(len(list(self.backups.iterdir())), 1)

    def test_corrupt_backup_or_newer_local_data_stops_recovery(self):
        conflict = self.active / "playline1/slot.whs"
        conflict.parent.mkdir()
        conflict.write_bytes(b"newest")
        with self.assertRaises(ValueError):
            self.run_recovery()
        self.assertEqual(conflict.read_bytes(), b"newest")
        self.assertFalse((self.active / "playline0/slot.whs").exists())
        conflict.unlink()
        (self.source / "playline1/slot.whs").write_bytes(b"broken")
        with self.assertRaises(ValueError):
            self.run_recovery()
        self.assertFalse(self.backups.exists())

    def test_second_account_and_symlinks_refused(self):
        second = self.home / "userdata/456/379430/remotecache.vdf"
        second.parent.mkdir(parents=True)
        second.write_bytes(self.index.read_bytes())
        with self.assertRaisesRegex(ValueError, "one KCD account"):
            self.run_recovery()
        second.unlink()
        os.symlink(self.source / "playline0", self.active / "playline0")
        with self.assertRaisesRegex(ValueError, "symlink"):
            self.run_recovery()
