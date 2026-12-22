import os
import struct
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace

from steam_multiuser import admin, metadata, permissions
from steam_multiuser.config import Config, library_path, parse_config


class MetadataTests(unittest.TestCase):
    def test_config_round_trip_and_invalid_paths(self):
        cfg = Config(Path("/mnt/One Drive/Steam"), "steam-users")
        self.assertEqual(parse_config(cfg.serialize()), cfg)
        for path in ("/", "relative", "/mnt/../home", ""):
            with self.assertRaises(ValueError):
                library_path(path)
        with self.assertRaises(ValueError):
            parse_config("LIBRARY=/steam\nsource /elsewhere")

    def test_truncated_or_duplicate_keyvalues_are_rejected(self):
        for text in ('"libraryfolders" {', '"a" "b" invalid', '"a" {} "a" {}', '"a" }'):
            with self.assertRaises(ValueError):
                metadata.parse(text)

    def test_registration_preserves_unrelated_library_and_unknown_fields(self):
        with TemporaryDirectory() as tmp:
            user = SimpleNamespace(pw_dir=tmp, pw_uid=os.getuid())
            vdf = Path(tmp) / ".local/share/Steam/steamapps/libraryfolders.vdf"
            vdf.parent.mkdir(parents=True)
            vdf.write_text(r"""// Steam
                "libraryfolders" {
                    "0" { "path" "/shared" "label" "Keep {this}" }
                    "1" { "path" "/other" "apps" { "99" "95" } }
                }""")
            edits = admin.registration_plan(user, Path("/shared"), {"42": "32"})
            self.assertEqual(len(edits), 1)
            data = metadata.parse(edits[0][2].decode())["libraryfolders"]
            self.assertEqual(data["1"], {"path": "/other", "apps": {"99": "95"}})
            self.assertEqual(data["0"]["label"], "Keep {this}")
            self.assertEqual(data["0"]["apps"], {"42": "32"})
            self.assertEqual(vdf.read_bytes(), edits[0][1])

    def test_named_acl_mask_limits_permissions(self):
        acl = struct.pack("<IHHIHHI", 2, 8, 7, 1003, 16, 5, 0xFFFFFFFF)
        self.assertEqual(permissions.effective(acl, 1003, 1003), 5)
