import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from steam_multiuser import diagnostics, isolation, metadata, permissions, runtime
from steam_multiuser.config import Config

SNIPER = "1628350"
LOGGER = "libexec/steam-runtime-tools-0/logger-0.bash"


@unittest.skipUnless(os.getuid(), "Steam Linux Runtime caches must be created unprivileged")
class RuntimeTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.home = self.root / "Alice's Steam home"
        self.home.mkdir()
        self.cfg = Config(self.root / "shared library [games]")
        self.depot = self.cfg.apps / "common" / "SteamLinuxRuntime_sniper"
        helper = self.depot / "pressure-vessel" / runtime.UNRUNTIME
        helper.parent.mkdir(parents=True)
        helper.write_text('#!/bin/sh\nprintf "%s\\n" "$PRESSURE_VESSEL_RUNTIME_BASE" "$@"\n')
        helper.chmod(0o755)
        (self.depot / "var").mkdir()
        (self.depot / "var/other-user").write_text("keep")
        self.update("1")

    def update(self, version):
        self.platform = "sniper_platform_3.0." + version
        platform = self.depot / self.platform
        self.source = platform / "files" / LOGGER
        self.source.parent.mkdir(parents=True)
        self.source.write_text("runtime " + version)
        self.source.chmod(0o444)
        (platform / "usr-mtree.txt.gz").write_bytes(version.encode())
        (self.depot / "run").write_text(f"dir={self.platform}\n# PRESSURE_VESSEL_PREFIX\n")
        (self.cfg.apps / f"appmanifest_{SNIPER}.acf").write_text(
            metadata.serialize(
                {
                    "AppState": {
                        "appid": SNIPER,
                        "buildid": version,
                        "installdir": self.depot.name,
                        "StateFlags": "4",
                    }
                }
            )
        )

    def dispatch(self, prefix, variable=None):
        env = {
            "PRESSURE_VESSEL_RUNTIME_BASE": str(self.depot),
            "PRESSURE_VESSEL_RUNTIME": self.platform,
        }
        return subprocess.check_output(
            [
                prefix / runtime.UNRUNTIME,
                "--variable-dir=" + str(variable or self.depot / "var"),
                "--",
                "game with spaces",
                "--literal=$HOME",
            ],
            env=env,
            text=True,
        ).splitlines()

    def test_private_sources_and_working_directories_are_independent(self):
        original = self.source.stat()
        other = self.root / "Bob"
        other.mkdir()
        first = runtime.prepare(self.cfg, self.home, SNIPER)
        second = runtime.prepare(self.cfg, other, SNIPER)
        self.assertNotEqual(first.work, second.work)
        files = []
        for rt in (first, second):
            self.assertFalse((rt.work / "other-user").exists())
            copy = rt.base / rt.platform / "files" / LOGGER
            self.assertFalse(copy.samefile(self.source))
            self.assertEqual(copy.stat().st_uid, os.getuid())
            os.link(copy, rt.work / "test-link")
            self.assertTrue(copy.samefile(rt.work / "test-link"))
            files.append(copy)
        self.assertFalse(files[0].samefile(files[1]))
        self.assertEqual(self.source.stat().st_ctime_ns, original.st_ctime_ns)
        self.assertEqual((self.depot / "var/other-user").read_text(), "keep")

    def test_dispatch_preserves_arguments_and_does_not_mask_shared_updates(self):
        rt = runtime.prepare(self.cfg, self.home, SNIPER)
        prefix = runtime.dispatch_prefix([rt])
        expected = ["--", "game with spaces", "--literal=$HOME"]
        self.assertEqual(
            self.dispatch(prefix), [str(rt.base), f"--variable-dir={rt.work}", *expected]
        )
        self.assertEqual(
            self.dispatch(prefix, "/custom"), [str(self.depot), "--variable-dir=/custom", *expected]
        )
        for name in ("compatdata", "shadercache"):
            (self.cfg.apps / name).mkdir()
            (self.home / name).mkdir()
        cmd = isolation.command(self.cfg, self.home, ["steam"], runtime_prefix=prefix)
        self.assertIn("PRESSURE_VESSEL_PREFIX", cmd)
        self.assertNotIn(str(self.depot), cmd)
        self.update("2")
        # An old launcher must not substitute its stale platform for a new one.
        self.assertEqual(self.dispatch(prefix)[0], str(self.depot))
        new = runtime.prepare(self.cfg, self.home, SNIPER)
        self.assertNotEqual(new.base, rt.base)
        self.assertFalse((new.base / rt.platform).exists())
        self.assertTrue((rt.base / rt.platform).is_dir())
        self.assertEqual(self.dispatch(runtime.dispatch_prefix([new]))[0], str(new.base))

    def test_preview_and_diagnostics_do_not_write_or_probe(self):
        report = diagnostics.Report()
        with patch("os.link", side_effect=AssertionError):
            rt = runtime.prepare(self.cfg, self.home, SNIPER, preview=True)
            runtime.diagnose(self.cfg, self.home, report)
        self.assertFalse((self.home / ".steam-multiuser").exists())
        self.assertFalse(rt.base.exists())
        self.assertEqual(report.warnings, 1)
        runtime.prepare(self.cfg, self.home, SNIPER)
        report = diagnostics.Report()
        with (
            patch("os.link", side_effect=AssertionError),
            patch.object(runtime, "copy_verified", side_effect=AssertionError),
        ):
            runtime.prepare(self.cfg, self.home, SNIPER, preview=True)
            runtime.diagnose(self.cfg, self.home, report)
        self.assertEqual((report.warnings, report.errors), (0, 0))

    def test_reuse_and_failure_recovery(self):
        old = runtime.prepare(self.cfg, self.home, SNIPER)
        with patch.object(runtime, "copy_verified", side_effect=AssertionError):
            self.assertEqual(runtime.prepare(self.cfg, self.home, SNIPER), old)
        self.update("2")
        new = runtime.discover(self.cfg, self.home, SNIPER)
        for failure in (
            "steam_multiuser.transfer.space",
            "steam_multiuser.transfer.verify",
            "os.link",
        ):
            with (
                self.subTest(failure=failure),
                patch(failure, side_effect=OSError("simulated failure")),
            ):
                with self.assertRaises(OSError):
                    runtime.prepare(self.cfg, self.home, SNIPER)
                self.assertFalse(new.base.exists())
                self.assertTrue(old.base.is_dir())
        self.assertTrue(runtime.prepare(self.cfg, self.home, SNIPER).base.is_dir())

    def test_shared_update_during_preparation_is_not_published(self):
        first = runtime.discover(self.cfg, self.home, SNIPER)
        real_copy = runtime.copy_verified

        def changing_copy(source, stage):
            real_copy(source, stage)
            self.update("2")

        warnings = []
        with (
            patch.dict(os.environ, {}, clear=True),
            patch.object(runtime, "copy_verified", side_effect=changing_copy),
        ):
            self.assertIsNone(runtime.launch_prefix(self.cfg, self.home, warnings.append))
        self.assertIn("changed during copying", warnings[0])
        self.assertFalse(first.base.exists())
        self.assertTrue(runtime.prepare(self.cfg, self.home, SNIPER).base.exists())

    def test_live_route_selection_and_scratch_exclusion(self):
        with patch.dict(os.environ, {}, clear=True):
            prefix = runtime.launch_prefix(self.cfg, self.home, self.fail)
        rt = runtime.discover(self.cfg, self.home, SNIPER)
        self.assertEqual(self.dispatch(prefix)[0], str(rt.base))
        scanned = set(permissions.children(self.cfg, excluded={self.depot / "var"}))
        self.assertNotIn(self.depot / "var/other-user", scanned)
        self.assertIn(self.source, scanned)

    def test_foreign_readonly_files_reported_and_explicit_overrides_respected(self):
        with patch("os.getuid", return_value=98765), patch("os.access", return_value=False):
            self.assertEqual(runtime.link_risks(self.depot / self.platform / "files"), (1, 1))
        warnings = []
        with patch.dict(os.environ, {"PRESSURE_VESSEL_PREFIX": "/custom"}):
            self.assertIsNone(runtime.launch_prefix(self.cfg, self.home, warnings.append))
        self.assertIn("overrides", warnings[0])
        self.assertFalse((self.home / ".steam-multiuser").exists())

    def test_bad_run_script_and_linked_cache_are_not_used(self):
        cache = self.home / ".steam-multiuser"
        cache.symlink_to(self.depot, target_is_directory=True)
        with self.assertRaises(ValueError):
            runtime.prepare(self.cfg, self.home, SNIPER)
        cache.unlink()
        (self.depot / "run").write_text("dir=../elsewhere\n# PRESSURE_VESSEL_PREFIX\n")
        with self.assertRaises(ValueError):
            runtime.prepare(self.cfg, self.home, SNIPER)
        self.assertFalse(cache.exists())
