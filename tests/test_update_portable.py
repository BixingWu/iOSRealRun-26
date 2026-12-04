import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from scripts.update_portable import activate_update, prepare_update


class PortableUpdateTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name)
        self.target, self.package = self.root / "installed", self.root / "package"
        for folder in (self.target, self.package):
            (folder / "_internal").mkdir(parents=True)
        (self.target / "iOSRealRun.exe").write_bytes(b"old app")
        (self.package / "iOSRealRun.exe").write_bytes(b"new app")
        (self.target / "_internal/old.dist-info").mkdir()
        (self.target / "_internal/old.dist-info/METADATA").write_text("old metadata")
        (self.target / "_internal/old.dll").write_bytes(b"old runtime")
        (self.package / "_internal/new.dll").write_bytes(b"new runtime")
        for name in ("config.local.yaml", "场地参考/boundaries.json",
                     "_internal/DeveloperDiskImage/15.6/DeveloperDiskImage.dmg", "routes/custom.gpx"):
            path = self.target / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"user data")

    def test_clean_update_preserves_data_and_keeps_rollback(self):
        stage, preserved = prepare_update(self.package, self.target)
        self.assertEqual(len(preserved), 4)
        self.assertFalse((stage / "_internal/old.dll").exists())
        self.assertFalse((stage / "_internal/old.dist-info").exists())
        backup = self.root / "backups/beta6"
        activate_update(stage, self.target, backup, lambda path: None)
        self.assertEqual((self.target / "iOSRealRun.exe").read_bytes(), b"new app")
        self.assertEqual((backup / "iOSRealRun.exe").read_bytes(), b"old app")
        for name in preserved:
            self.assertEqual((self.target / name).read_bytes(), b"user data")

    def test_failed_self_test_restores_original_installation(self):
        stage, _ = prepare_update(self.package, self.target)
        def fail(path):
            raise RuntimeError("self-test failed")
        with self.assertRaisesRegex(RuntimeError, "self-test failed"):
            activate_update(stage, self.target, self.root / "backup", fail)
        self.assertEqual((self.target / "iOSRealRun.exe").read_bytes(), b"old app")
        self.assertTrue((self.target / "_internal/old.dll").exists())
        self.assertTrue(stage.exists())

    def test_failed_directory_swap_restores_original(self):
        import os
        replace = os.replace
        stage, _ = prepare_update(self.package, self.target)
        def locked(source, destination):
            if Path(source) == stage:
                raise PermissionError("application still running")
            return replace(source, destination)
        with patch("scripts.update_portable.os.replace", side_effect=locked):
            with self.assertRaises(PermissionError):
                activate_update(stage, self.target, self.root / "backup", lambda path: None)
        self.assertEqual((self.target / "iOSRealRun.exe").read_bytes(), b"old app")

    def test_rejects_escape_and_vendor_preservation(self):
        for value in ("../outside", "..\\outside", "/absolute", "C:/outside", "_internal", "_internal/old.dll"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                prepare_update(self.package, self.target, [value])

    def test_rejects_unsafe_or_existing_backups(self):
        stage, _ = prepare_update(self.package, self.target)
        for backup in (self.root.parent / "outside", self.target / "backup", stage / "backup", self.root, self.package):
            with self.subTest(backup=backup), self.assertRaises(ValueError):
                activate_update(stage, self.target, backup, lambda path: None)
        self.assertEqual((self.target / "iOSRealRun.exe").read_bytes(), b"old app")

    def test_user_data_conflict_does_not_replace_installation(self):
        (self.package / "config.local.yaml").write_bytes(b"conflicting defaults")
        with self.assertRaises(ValueError):
            prepare_update(self.package, self.target)
        self.assertEqual((self.target / "config.local.yaml").read_bytes(), b"user data")
