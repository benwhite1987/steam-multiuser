import json
import os
import stat
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from steam_multiuser import cloud, metadata, proton, transaction
from steam_multiuser.config import Config

APPID = "3658110"


@unittest.skipUnless(os.getuid(), "Proton copies are deliberately unprivileged")
class PrivateProtonTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.cfg = Config(self.root / "library")
        self.home = self.root / "alice"
        (self.home / "config").mkdir(parents=True)
        self.stock = self.cfg.apps / "common/Proton 10.0"
        (self.stock / "files/dxvk").mkdir(parents=True)
        self.payload = self.stock / "files/dxvk/d3d10core.dll"
        self.payload.write_bytes(b"fixture")
        self.payload.chmod(0o555)
        (self.stock / "files/alias").symlink_to("dxvk/d3d10core.dll")
        (self.stock / "files/steampipe_fixups_mtime").write_text("old")
        (self.stock / "version").write_text("Proton 10")
        (self.stock / "proton").write_text("not executed by preparation")
        (self.stock / "proton").chmod(0o755)
        (self.stock / "toolmanifest.vdf").write_text(
            '"manifest" { "commandline" "/proton %verb%" "require_tool_appid" "1628350" }'
        )
        (self.stock / proton.FIXUPS).write_text(
            json.dumps(
                {
                    "empty_dirs": ["files/empty"],
                    "no_write_paths": ["files/dxvk/d3d10core.dll"],
                }
            )
        )
        self.manifest = self.cfg.apps / f"appmanifest_{APPID}.acf"
        self.update("1")
        self.tool = proton.build(self.cfg, APPID)
        self.link = self.tool.registration(self.home)
        self.system = self.root / "distro"
        self.override = patch.object(proton, "SYSTEM_TOOLS", (self.system,))
        self.override.start()
        self.addCleanup(self.override.stop)

    def update(self, buildid, flags="4"):
        self.manifest.write_text(
            metadata.serialize(
                {
                    "AppState": {
                        "appid": APPID,
                        "name": self.stock.name,
                        "installdir": self.stock.name,
                        "StateFlags": flags,
                        "buildid": buildid,
                    }
                }
            )
        )

    def test_preparing_is_private_idempotent_and_does_not_execute_the_tool(self):
        original = self.payload.stat()
        original_acf = self.manifest.read_bytes()
        proton.prepare(self.cfg, self.home, APPID, preview=True)
        self.assertFalse(self.link.parent.exists())
        self.assertFalse(self.tool.cache(self.home).exists())
        proton.prepare(self.cfg, self.home, APPID)
        copy = self.link / "files/dxvk/d3d10core.dll"
        self.assertFalse(copy.samefile(self.payload))
        self.assertEqual(copy.stat().st_uid, os.getuid())
        self.assertTrue((self.link / "files/alias").samefile(copy))
        self.assertFalse((self.link / "files/steampipe_fixups_mtime").exists())
        self.assertEqual(proton.registered(self.link.parent), {self.tool.key: self.tool.label})
        self.assertEqual(self.tool.key, "proton-steam-multiuser-3658110")
        # Reproduce the operation that failed even when the DLL was already 0555.
        copy.chmod(stat.S_IMODE(copy.stat().st_mode) & ~0o222)
        self.assertEqual(self.payload.stat().st_ctime_ns, original.st_ctime_ns)
        self.assertEqual(self.manifest.read_bytes(), original_acf)
        with patch.object(proton, "_stage", side_effect=AssertionError):
            proton.prepare(self.cfg, self.home, APPID)

    def legacy(self):
        proton.prepare(self.cfg, self.home, APPID)
        descriptor = self.link / "compatibilitytool.vdf"
        legacy = "steam-multiuser-3658110"
        descriptor.write_text(self.tool.descriptor().replace(self.tool.key, legacy))
        config = self.home / "config/config.vdf"
        config.write_bytes(
            b'// "name" "steam-multiuser-3658110"\r\n'
            b'"Settings" { "other" "steam-multiuser-3658110" "CompatToolMapping" {\r\n'
            b' "0" { "name" "proton-cachyos-slr" } "379430" { "name"  "steam-multiuser-3658110" '
            b'"config" "steam-multiuser-3658110" "priority" "250" } } }\r\n'
        )
        return descriptor, config

    def test_legacy_registration_blocks_launch_and_migrates_offline(self):
        descriptor, config = self.legacy()
        old = config.read_bytes()
        before = descriptor.read_bytes()
        with self.assertRaisesRegex(ValueError, "migrate-proton-ids"):
            proton.check_cloud_ids(self.home)
        with self.assertRaisesRegex(ValueError, "migrate-proton-ids"):
            proton.prepare(self.cfg, self.home, APPID)
        cloud.migrate_ids(self.cfg, self.home, preview=True)
        self.assertEqual(before, descriptor.read_bytes())
        self.assertEqual(old, config.read_bytes())
        with patch.object(transaction, "offline", side_effect=ValueError("running")):
            with self.assertRaisesRegex(ValueError, "running"):
                cloud.migrate_ids(self.cfg, self.home, preview=False)
        self.assertEqual(before, descriptor.read_bytes())
        with patch.object(transaction, "offline"):
            cloud.migrate_ids(self.cfg, self.home, preview=False)
            cloud.migrate_ids(self.cfg, self.home, preview=False)
        proton.check_cloud_ids(self.home)
        self.assertEqual(
            config.read_bytes(),
            old.replace(b'"name"  "steam-multiuser-', b'"name"  "proton-steam-multiuser-'),
        )
        self.assertEqual(descriptor.read_text(), self.tool.descriptor())
        self.assertEqual(proton.mappings(self.home)["379430"], self.tool.key)
        self.assertEqual(len(list((self.home / ".steam-multiuser").glob("cloud-ids-*"))), 1)

    def test_failed_mapping_commit_reverts_the_descriptor(self):
        descriptor, config = self.legacy()
        before = descriptor.read_bytes(), config.read_bytes()
        real_atomic = transaction.atomic

        def fail_config(path, *args):
            if path == config:
                raise OSError("simulated write failure")
            real_atomic(path, *args)

        with patch.object(transaction, "offline"), patch.object(transaction, "atomic", fail_config):
            with self.assertRaisesRegex(OSError, "simulated"):
                cloud.migrate_ids(self.cfg, self.home, preview=False)
        self.assertEqual(before, (descriptor.read_bytes(), config.read_bytes()))

    def test_interrupted_migration_and_missing_selection_are_detected(self):
        descriptor, config = self.legacy()
        descriptor.write_text(self.tool.descriptor())
        with self.assertRaisesRegex(ValueError, "Legacy private Proton selection"):
            proton.check_cloud_ids(self.home)
        with patch.object(transaction, "offline"):
            cloud.migrate_ids(self.cfg, self.home, preview=False)
        self.link.unlink()
        with self.assertRaisesRegex(ValueError, "Missing private tool"):
            proton.check_cloud_ids(self.home)
        self.assertEqual(proton.mappings(self.home)["379430"], self.tool.key)

    def test_two_users_do_not_share_writable_inodes(self):
        second = self.root / "bob"
        second.mkdir()
        proton.prepare(self.cfg, self.home, APPID)
        proton.prepare(self.cfg, second, APPID)
        first = self.link / "files/alias"
        other = self.tool.registration(second) / "files/alias"
        self.assertFalse(first.samefile(other))
        first.chmod(0o700)
        self.assertEqual(stat.S_IMODE(other.stat().st_mode), 0o555)
        self.assertEqual(stat.S_IMODE(self.payload.stat().st_mode), 0o555)

    def test_only_opted_in_tools_refresh_and_failed_updates_preserve_previous(self):
        warnings = []
        proton.refresh(self.cfg, self.home, warnings.append)
        self.assertFalse(self.link.parent.exists())
        proton.prepare(self.cfg, self.home, APPID)
        previous = self.link.resolve()
        self.update("2", flags="6")
        proton.refresh(self.cfg, self.home, warnings.append)
        self.assertIn("not fully installed", warnings[-1])
        self.update("2")
        with patch("steam_multiuser.transfer.space", side_effect=ValueError("low space")):
            proton.refresh(self.cfg, self.home, warnings.append)
        self.assertIn("low space", warnings[-1])
        self.assertEqual(self.link.resolve(), previous)
        with patch("steam_multiuser.transfer.verify", side_effect=ValueError("mismatch")):
            proton.refresh(self.cfg, self.home, warnings.append)
        self.assertIn("mismatch", warnings[-1])
        self.assertEqual(self.link.resolve(), previous)
        proton.refresh(self.cfg, self.home, warnings.append)
        self.assertNotEqual(self.link.resolve(), previous)
        self.assertTrue(previous.is_dir())

    def test_reject_foreign_link_and_unsafe_fixup_target(self):
        self.link.parent.mkdir()
        self.link.symlink_to(self.stock)
        with self.assertRaisesRegex(ValueError, "Unmanaged"):
            proton.prepare(self.cfg, self.home, APPID)
        self.assertTrue(self.link.samefile(self.stock))
        self.link.unlink()
        (self.stock / proton.FIXUPS).write_text(
            '{"no_write_paths":["../../unrelated"],"empty_dirs":[]}'
        )
        with self.assertRaisesRegex(ValueError, "Invalid path"):
            proton.prepare(self.cfg, self.home, APPID)
        self.assertFalse(self.link.is_symlink())

    def test_stale_default_recommends_system_tool_and_preserves_valid_selection(self):
        distro = self.system / "proton-cachyos-slr"
        distro.mkdir(parents=True)
        for filename in ("toolmanifest.vdf", "proton"):
            (distro / filename).write_bytes((self.stock / filename).read_bytes())
        (distro / "proton").chmod(0o755)
        (distro / "compatibilitytool.vdf").write_text(
            '"compatibilitytools" { "compat_tools" { "proton-cachyos-slr" {'
            ' "install_path" "." "display_name" "Distro Proton" } } }'
        )
        config = self.home / "config/config.vdf"
        before = metadata.serialize(
            {
                "Settings": {
                    "CompatToolMapping": {
                        "0": {"name": "proton-cachyos"},
                        "379430": {"name": "proton-cachyos-slr"},
                        "42": {"name": "proton_10"},
                    }
                }
            }
        )
        config.write_text(before)
        warnings = []
        with (
            patch.object(proton, "fixup_targets", return_value=[self.stock.stat()]),
            patch("steam_multiuser.proton.os.getuid", return_value=98765),
        ):
            proton.diagnose(self.cfg, self.home, warnings.append)
        self.assertTrue(any("--prepare-proton 3658110" in item for item in warnings))
        self.assertFalse(any("default" in item and "proton-cachyos" in item for item in warnings))
        self.assertNotIn("379430", " ".join(warnings))
        self.assertEqual(config.read_text(), before)
        self.assertFalse(self.link.parent.exists())
