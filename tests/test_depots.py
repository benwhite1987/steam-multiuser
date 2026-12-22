import tempfile
import unittest
from pathlib import Path

from steam_multiuser import depots, metadata
from steam_multiuser.config import Config


class DepotTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.cfg = Config(Path(temp.name) / "library")
        (self.cfg.apps / "common").mkdir(parents=True)
        (self.cfg.apps / "downloading").mkdir()

    def manifest(self, appid, name, installdir, *, depots=None, size="10", flags="4", result="0"):
        (self.cfg.apps / "common" / installdir).mkdir(exist_ok=True)
        record = {
            "AppState": {
                "appid": appid,
                "name": name,
                "installdir": installdir,
                "StateFlags": flags,
                "SizeOnDisk": size,
                "UpdateResult": result,
                "InstalledDepots": depots or {},
            }
        }
        (self.cfg.apps / f"appmanifest_{appid}.acf").write_text(metadata.serialize(record))

    def test_empty_windows_payload_is_damaged(self):
        self.manifest("34030", "Napoleon", "Napoleon Total War", size="0")
        (self.cfg.apps / "common/Napoleon Total War/installscript.vdf").write_text("script")
        self.manifest("379430", "KCD", "KingdomComeDeliverance", depots={"379431": {"size": "1"}})
        (self.cfg.apps / "common/KingdomComeDeliverance/game.exe").write_text("ok")
        damaged, busy, leftovers = depots.inspect(self.cfg)
        self.assertEqual([item["appid"] for item in damaged], ["34030"])
        self.assertEqual(damaged[0]["files"], 1)
        self.assertEqual(busy, [])
        self.assertEqual(leftovers, [])

    def test_leftover_download_is_busy_even_after_steam_exits(self):
        self.manifest("1722860", "Munchkin Digital", "Munchkin Digital", size="0")
        leftover = self.cfg.apps / "downloading/1722860"
        leftover.mkdir()
        (leftover / "chunk").write_text("partial")
        damaged, busy, leftovers = depots.inspect(self.cfg)
        self.assertEqual(damaged[0]["appid"], "1722860")
        self.assertEqual(busy[0][0], "1722860")
        self.assertEqual(leftovers[0][0], "1722860")

    def test_healthy_update_required_title_is_not_damaged(self):
        self.manifest(
            "214950",
            "Rome II",
            "Total War Rome II",
            depots={"212301": {"size": "1"}},
            size="100",
            flags="6",
        )
        (self.cfg.apps / "common/Total War Rome II/game").write_text("ok")
        damaged, busy, leftovers = depots.inspect(self.cfg)
        self.assertEqual(damaged, [])
        self.assertEqual(busy, [])
        self.assertEqual(leftovers, [])
