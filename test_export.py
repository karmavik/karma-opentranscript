import io
import unittest
from xml.etree import ElementTree as ET
from zipfile import ZipFile
from transcript_export import docx_bytes, paragraphs, timestamp

class ExportTest(unittest.TestCase):
    def test_roundtrip(self):
        raw = [
            {"start": 0.1, "end": 1.3, "text": "He go to school.", "speaker": "Unassigned"},
            {"start": 1.5, "end": 2.8, "text": "A < B & C.", "speaker": "Unassigned"},
            {"start": 3.0, "end": 3.9, "text": "Hello!", "speaker": "Guest"},
        ]
        blocks = paragraphs(raw)
        self.assertEqual(len(blocks), 2)
        self.assertEqual(blocks[0]["text"], "He go to school. A < B & C.")
        self.assertEqual((blocks[0]["start"], blocks[0]["end"]), (0.1, 2.8))
        with ZipFile(io.BytesIO(docx_bytes("Example & test", blocks))) as archive:
            self.assertIsNone(archive.testzip())
            xml = archive.read("word/document.xml")
            root = ET.fromstring(xml)
            text = " ".join(root.itertext())
            self.assertIn("He go to school. A < B & C.", text)
            self.assertIn("Guest", text)
    def test_invalid_times(self):
        for start, end in [(-1, 0), (2, 1), (float("nan"), 1), (0, float("inf"))]:
            with self.subTest(start=start, end=end), self.assertRaises(ValueError):
                paragraphs([{"start": start, "end": end, "text": "test"}])
    def test_timestamp(self):
        self.assertEqual(timestamp(3661.9), "01:01:01")

if __name__ == "__main__":
    unittest.main()
