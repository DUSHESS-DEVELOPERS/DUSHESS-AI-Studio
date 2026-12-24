import tempfile
import unittest
from pathlib import Path

from tools import package


class ReleasePrivacy(unittest.TestCase):
    def test_windows_wheels_are_pinned(self):
        self.assertIn("windows.lock", package.WINDOWS_FILES)
        package.check_lock((package.ROOT / "windows.lock").read_bytes(), package.REQUIREMENTS)
        row = b"sample==1.0 --hash=sha256:" + b"0" * 64
        for raw in (b"", row[:-1], row + b"\n" + row, row + b"\n--no-index",
                    row.replace(b"1.0", b"2.0")):
            with self.subTest(raw=raw), self.assertRaises(ValueError):
                package.check_lock(raw, "sample==1.0\n")

    def test_backend_rejects_extra_and_missing_modules(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            for name in package.BACKEND_FILES:
                path = root / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.touch()
            (root / "backend/.env").write_bytes(b"test")
            self.assertEqual(
                set(package.backend_sources(root)), set(package.BACKEND_FILES)
            )
            draft = root / "backend/tools/private_draft.py"
            draft.write_bytes(b"test")
            with self.assertRaisesRegex(ValueError, "private_draft"):
                package.backend_sources(root)
            draft.unlink()
            (root / "backend/main.py").unlink()
            with self.assertRaisesRegex(ValueError, "main.py"):
                package.backend_sources(root)

    def test_distribution_files(self):
        for name in ("index.html", "mark.svg", "assets/index-Do5hT-v-.css"):
            self.assertTrue(package.dist_allowed(Path(name)), name)
        for name in ("assets/profile.js", "assets/.env", "assets/key-12345678.js.map"):
            self.assertFalse(package.dist_allowed(Path(name)), name)

    def test_license_names(self):
        for name in (
            "LICENSE",
            "license.md",
            "COPYING.txt",
            "NOTICE",
            "LICENSE-MIT",
            "LICENSE-APACHE-2.0",
        ):
            self.assertTrue(package.notice_allowed(name), name)
        for name in ("license-key.txt", "NOTICE.local", "license.bak"):
            with self.assertRaises(ValueError):
                package.notice_allowed(name)
        self.assertFalse(package.notice_allowed("package.json"))
