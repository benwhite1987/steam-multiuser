import os
import unittest
from contextlib import ExitStack
from pathlib import Path
from subprocess import CalledProcessError
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

from steam_multiuser import admin, metadata, proton, transaction, transfer
from steam_multiuser.config import Config, steam_home


class TransferTests(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.root = Path(stack.enter_context(TemporaryDirectory())).resolve()
        self.cfg = Config(self.root / "shared")
        (self.cfg.apps / "common").mkdir(parents=True)
        (self.cfg.apps / "workshop").mkdir()
        self.users = []
        self.txn = transaction.Transaction()
        self.txn.log = self.root / "state" / "test.jsonl"
        # The temporary user's process owns these private fixtures. The separate
        # Bubblewrap CLI tests exercise the real administrative checks.
        stack.enter_context(patch.object(admin, "managed_library"))
        stack.enter_context(patch.object(transfer, "members", return_value=self.users))
        stack.enter_context(patch.object(transfer, "offline"))
        stack.enter_context(patch.object(Config, "gid", os.getgid()))
        stack.enter_context(patch.object(self.txn, "record"))
        self.alice = self.game("alice")

    def game(self, name):
        user = SimpleNamespace(pw_name=name, pw_dir=str(self.root / name), pw_uid=os.getuid())
        self.users.append(user)
        apps = steam_home(user) / "steamapps"
        folder = apps / "common/Lab Game"
        folder.mkdir(parents=True)
        (folder / "example").write_text("unchanged")
        (apps / "appmanifest_42.acf").write_text(
            '"AppState" { "appid" "42" "buildid" "7" "StateFlags" "4" '
            '"BytesToDownload" "128" "installdir" "Lab Game" }'
        )
        (apps / "libraryfolders.vdf").write_text(
            metadata.serialize(
                {
                    "libraryfolders": {
                        "0": {"path": str(apps.parent), "apps": {"42": "123", "98": "1"}}
                    }
                }
            )
        )
        return apps

    def test_migration_copies_content_and_keeps_exact_recovery_data(self):
        content = self.alice / "workshop/content/42"
        content.mkdir(parents=True)
        (content / "mod").write_text("custom")
        original = (self.alice / "appmanifest_42.acf").read_bytes()
        transfer.migrate(self.cfg, self.txn)
        self.assertEqual((self.cfg.apps / "appmanifest_42.acf").read_bytes(), original)
        self.assertEqual((self.cfg.apps / "workshop/content/42/mod").read_text(), "custom")
        self.assertEqual((self.alice / "common/Lab Game/example").read_text(), "unchanged")
        self.assertEqual(next(self.alice.glob(".*.bak")).read_bytes(), original)
        registration = metadata.parse((self.alice / "libraryfolders.vdf").read_text())
        self.assertIn("42", metadata.entry(registration, self.cfg.library)["apps"])
        self.assertEqual(registration["libraryfolders"]["0"]["apps"], {"98": "1"})

    def test_conflicting_same_name_is_not_a_duplicate(self):
        bob = self.game("bob")
        unique = bob / "common/Lab Game/unique.txt"
        unique.write_text("user data")
        with self.assertRaisesRegex(ValueError, "Different content"):
            transfer.migrate(self.cfg, self.txn)
        self.assertEqual(unique.read_text(), "user data")
        self.assertTrue((self.alice / "appmanifest_42.acf").exists())
        self.assertFalse((self.cfg.apps / "common/Lab Game").exists())

    def test_migration_does_not_share_personal_proton_tools(self):
        valve = self.alice / "appmanifest_3658110.acf"
        valve.write_text('"AppState" { "appid" "3658110" "installdir" "Proton 10.0" }')
        transfer.migrate(self.cfg, self.txn)
        self.assertTrue(valve.is_file())
        self.assertFalse((self.cfg.apps / valve.name).exists())
        self.assertEqual(
            proton.shared_for(self.alice.parent, {"3658110": "5", "42": "12"}),
            {"42": "12"},
        )

    def test_rsync_or_manifest_copy_failure_keeps_source(self):
        for target in ("subprocess.run", "steam_multiuser.transaction.atomic"):
            with self.subTest(target=target):
                # A retry has its own journal; failed staging directories are retained.
                txn = transaction.Transaction()
                with patch(target, side_effect=CalledProcessError(23, "rsync")):
                    with patch.object(txn, "record"), self.assertRaises(CalledProcessError):
                        transfer.migrate(self.cfg, txn)
                self.assertTrue((self.alice / "appmanifest_42.acf").exists())
                self.assertTrue((self.alice / "common/Lab Game/example").exists())
                self.assertFalse((self.cfg.apps / "appmanifest_42.acf").exists())

    def test_same_counts_but_different_bytes_are_not_verified(self):
        source = self.alice / "common/Lab Game"
        dest = self.cfg.apps / "common/Lab Game"
        dest.mkdir()
        (dest / "example").write_text("different")
        with self.assertRaisesRegex(ValueError, "Conflicting"):
            transfer.verify(source, dest)

    def test_no_space_or_interruption_keeps_the_personal_install_active(self):
        source = self.alice / "appmanifest_42.acf"
        original = source.read_bytes()
        with patch("shutil.disk_usage", return_value=SimpleNamespace(free=0)):
            with self.assertRaisesRegex(ValueError, "available"):
                transfer.migrate(self.cfg, self.txn)
        self.assertEqual(list((self.cfg.apps / "common").iterdir()), [])
        with patch.object(transfer, "verify", side_effect=KeyboardInterrupt):
            with self.assertRaises(KeyboardInterrupt):
                transfer.migrate(self.cfg, self.txn)
        self.assertEqual(source.read_bytes(), original)
        self.assertFalse((self.cfg.apps / "appmanifest_42.acf").exists())
        self.assertFalse((self.cfg.apps / "common/Lab Game").exists())

    def test_move_rejects_nested_mount_and_never_discards_source_on_failed_config(self):
        source = self.cfg.apps / "common/example"
        source.write_text("original data")
        dest = self.root / "target"
        config = self.root / "settings"
        config.write_text(self.cfg.serialize())
        with (
            patch.object(admin, "trusted_parent"),
            patch.object(admin, "repair"),
            patch.object(transfer, "legacy_hook", return_value=False),
            patch.object(transfer, "CONF", config),
        ):
            with patch.object(transfer, "mountpoints", return_value={self.cfg.apps / "compatdata"}):
                with self.assertRaisesRegex(ValueError, "Nested mounts"):
                    transfer.move(self.cfg, str(dest), self.txn)
            self.assertFalse(dest.exists())
            with patch.object(self.txn, "replace", side_effect=OSError("config write failed")):
                with self.assertRaisesRegex(OSError, "config write failed"):
                    transfer.move(self.cfg, str(dest), self.txn)
        self.assertEqual(source.read_text(), "original data")
        self.assertEqual((dest / "steamapps/common/example").read_text(), source.read_text())
        self.assertEqual(config.read_text(), self.cfg.serialize())
