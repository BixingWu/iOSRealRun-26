import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from iosrealrun.runtime_security import dependency_inventory, runtime_report, version_errors


class RuntimeSecurityTests(unittest.TestCase):
    def test_rejects_old_bundled_runtime(self):
        self.assertEqual(len(version_errors((3, 12, 10), "OpenSSL 3.0.16 1 Dec 2026")), 2)
        self.assertTrue(version_errors((3, 12, 16), "OpenSSL 3.5.9 1 Dec 2026"))
        self.assertTrue(version_errors((3, 12, 15), "OpenSSL 3.5.10 1 Dec 2026"))

    def test_accepts_reviewed_security_releases(self):
        self.assertEqual(version_errors((3, 12, 16), "OpenSSL 3.5.10 1 Dec 2026"), [])
        self.assertEqual(version_errors((3, 12, 17), "OpenSSL 3.5.11 1 Dec 2026"), [])

    def test_unreviewed_branch_does_not_pass_by_numeric_order(self):
        self.assertTrue(version_errors((3, 15, 0), "OpenSSL 3.5.10 1 Dec 2026"))
        self.assertTrue(version_errors((3, 12, 16), "OpenSSL 3.6.0 1 Dec 2026"))

    def test_detects_old_metadata_left_by_overlay_update(self):
        with tempfile.TemporaryDirectory() as directory:
            for folder, name, version in (("demo_pkg-1.dist-info", "Demo_Pkg", "1"),
                                          ("demo_pkg-2.dist-info", "demo-pkg", "2")):
                path = Path(directory) / folder
                path.mkdir()
                (path / "METADATA").write_text(f"Name: {name}\nVersion: {version}\n", encoding="utf-8")
            self.assertEqual(dependency_inventory(directory), {"demo-pkg": ["1", "2"]})

    def test_openssl_3_patch_component_comes_from_version_text(self):
        with patch("iosrealrun.runtime_security.sys.version_info", (3, 12, 16)), \
                patch("iosrealrun.runtime_security.ssl.OPENSSL_VERSION", "OpenSSL 3.5.10 1 Dec 2026"), \
                patch("iosrealrun.runtime_security.ssl.OPENSSL_VERSION_INFO", (3, 5, 0, 10, 0)), \
                patch("iosrealrun.runtime_security.dependency_inventory", return_value={}):
            self.assertEqual(runtime_report()["errors"], [])
