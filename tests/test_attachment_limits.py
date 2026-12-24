import tempfile
import unittest
from io import BytesIO
from pathlib import Path
from unittest.mock import patch

from PIL import Image

from backend import store
from backend.tools import documents


class AttachmentLimits(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        (self.root / "attachments").mkdir()
        for mod in (store, documents):
            self.enterContext(patch.object(mod, "DATA", self.root))
        self.enterContext(patch.object(store, "DB", self.root / "test.db"))
        store.init()

    @staticmethod
    def image(fmt):
        data = BytesIO()
        Image.new("RGB", (4, 3), "white").save(data, format=fmt)
        return data.getvalue()

    def test_only_registered_formats_for_chat(self):
        for fmt in ("PNG", "JPEG", "WEBP"):
            raw = self.image(fmt)
            with self.subTest(fmt=fmt), patch.object(Image, "open", wraps=Image.open) as op:
                result = documents.upload("test." + fmt.lower(), raw)
                self.assertEqual(result["mime"], Image.MIME[fmt])
                self.assertEqual((self.root / "attachments" / result["id"]).read_bytes(), raw)
                self.assertEqual(set(op.call_args.kwargs["formats"]), {"JPEG", "PNG", "WEBP"})

    def test_reject_before_opening_unneeded_images(self):
        with patch.object(Image, "open") as op, self.assertRaises(ValueError):
            documents.upload("example.png", b"input", kb=True)
        op.assert_not_called()

    def test_bad_attachment_leaves_no_partial_data(self):
        for data in (b"not an image", self.image("TIFF")):
            with self.assertRaises(ValueError):
                documents.upload("test.jpg", data)
        with patch("backend.files.os.fsync", side_effect=OSError("no space")):
            with self.assertRaises(ValueError):
                documents.upload("test.png", self.image("PNG"))
        self.assertEqual(list((self.root / "attachments").iterdir()), [])
        with store.connection() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM files").fetchone()[0], 0)

    def test_extracted_text_limit_stops_the_reader(self):
        def lines():
            yield "one"
            yield "two"
            self.fail("read past limit")

        self.assertEqual(documents.join_text(["one", "two"], 7), "one\ntwo")
        with self.assertRaises(ValueError):
            documents.join_text(lines(), 6)
