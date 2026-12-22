import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from steam_multiuser import compat, metadata, proton, transaction
from steam_multiuser.config import Config


@unittest.skipUnless(os.getuid(), "compatibility edits are deliberately unprivileged")
class CompatTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.cfg = Config(self.root / "library")
        self.home = self.root / "Steam"
        (self.home / "config").mkdir(parents=True)
        self.system = self.root / "distro"
        distro = self.system / "proton-cachyos-slr"
        distro.mkdir(parents=True)
        (distro / "toolmanifest.vdf").write_text('"manifest" { "commandline" "/proton %verb%" }')
        (distro / "proton").write_text("tool")
        (distro / "proton").chmod(0o755)
        (distro / "compatibilitytool.vdf").write_text(
            '"compatibilitytools" { "compat_tools" { "proton-cachyos-slr" {'
            ' "install_path" "." "display_name" "Distro Proton" } } }'
        )
        self.override = patch.object(proton, "SYSTEM_TOOLS", (self.system,))
        self.override.start()
        self.addCleanup(self.override.stop)
        self.config = self.home / "config/config.vdf"
        self.config.write_bytes(
            b'// keep "name" "proton-cachyos"\r\n'
            b'"Settings" { "other" "proton-cachyos" "CompatToolMapping" {\r\n'
            b' "0" { "name" "proton-cachyos" "priority" "75" }'
            b' "1129580" { "name"  "proton-cachyos" } } }\r\n'
        )

    def test_preview_and_offline_normalize_only_mapping_names(self):
        before = self.config.read_bytes()
        compat.normalize(self.cfg, self.home, preview=True)
        self.assertEqual(self.config.read_bytes(), before)
        with patch.object(transaction, "offline", side_effect=ValueError("running")):
            with self.assertRaisesRegex(ValueError, "running"):
                compat.normalize(self.cfg, self.home, preview=False)
        self.assertEqual(self.config.read_bytes(), before)
        with patch.object(transaction, "offline"):
            compat.normalize(self.cfg, self.home, preview=False)
            compat.normalize(self.cfg, self.home, preview=False)
        after = self.config.read_bytes()
        self.assertEqual(
            after,
            before.replace(
                b'"name" "proton-cachyos" "priority"',
                b'"name" "proton-cachyos-slr" "priority"',
            ).replace(
                b'"name"  "proton-cachyos"', b'"name"  "proton-cachyos-slr"'
            ),
        )
        self.assertEqual(proton.mappings(self.home)["0"], "proton-cachyos-slr")
        self.assertIn(b'// keep "name" "proton-cachyos"', after)
        self.assertIn(b'"other" "proton-cachyos"', after)
        self.assertEqual(len(list((self.home / ".steam-multiuser").glob("compat-*"))), 1)

    def test_missing_default_blocks_launch_until_normalized(self):
        with self.assertRaisesRegex(ValueError, "normalize-compat"):
            compat.check_launch(self.home)
        with patch.object(transaction, "offline"):
            compat.normalize(self.cfg, self.home, preview=False)
        compat.check_launch(self.home)

    def test_unknown_missing_default_still_blocks_launch(self):
        self.config.write_text(
            metadata.serialize(
                {"Settings": {"CompatToolMapping": {"0": {"name": "proton-missing"}}}}
            )
        )
        with self.assertRaisesRegex(ValueError, "select an installed tool"):
            compat.check_launch(self.home)
