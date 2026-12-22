import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from steam_multiuser import desktop


@unittest.skipUnless(os.getuid(), "desktop entries are per gaming user")
class DesktopTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name).resolve()
        (self.home / ".config/autostart").mkdir(parents=True)
        (self.home / ".local/share/Steam").mkdir(parents=True)
        self.autostart = self.home / ".config/autostart/steam-native.desktop"
        self.autostart.write_text(
            "[Desktop Entry]\n"
            "Name=Steam (Native)\n"
            "Exec=/usr/bin/steam-native %U -silent\n"
            "Type=Application\n"
        )
        self.launcher = patch.object(desktop, "launcher", return_value=Path("/usr/local/bin/steam-multiuser-v2"))
        self.launcher.start()
        self.addCleanup(self.launcher.stop)
        # CI runners have no Steam package, so do not read the host desktop file.
        stock = (
            "[Desktop Entry]\n"
            "Name=Steam\n"
            "Type=Application\n"
            "Exec=/usr/bin/steam %U\n"
            "Actions=Store;\n"
            "\n"
            "[Desktop Action Store]\n"
            "Name=Store\n"
            "Exec=/usr/bin/steam steam://store\n"
        )
        self.stock = patch.object(desktop, "_stock", return_value=stock)
        self.stock.start()
        self.addCleanup(self.stock.stop)

    def test_preview_install_and_remove_restore_autostart(self):
        before = self.autostart.read_bytes()
        desktop.install(preview=True, home=self.home)
        self.assertEqual(self.autostart.read_bytes(), before)
        self.assertFalse((self.home / ".local/share/applications/steam.desktop").exists())
        desktop.install(home=self.home)
        text = self.autostart.read_text()
        self.assertIn("/usr/local/bin/steam-multiuser-v2 --launch -- %U -silent", text)
        self.assertIn(desktop.MARKER, text)
        menu = (self.home / ".local/share/applications/steam.desktop").read_text()
        self.assertIn("--launch -- %U", menu)
        self.assertIn("--launch -- steam://store", menu)
        desktop.install(home=self.home)
        desktop.remove(home=self.home)
        self.assertEqual(self.autostart.read_bytes(), before)
        self.assertFalse((self.home / ".local/share/applications/steam.desktop").exists())

    def test_rewrite_keeps_unrelated_keys(self):
        rendered = desktop.render(
            "[Desktop Entry]\nExec=/usr/bin/steam steam://open/games\nIcon=steam\n",
            "/usr/local/bin/steam-multiuser-v2",
        )
        self.assertIn("Exec=/usr/local/bin/steam-multiuser-v2 --launch -- steam://open/games", rendered)
        self.assertIn("Icon=steam", rendered)
