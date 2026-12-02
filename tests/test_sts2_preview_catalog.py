"""Check that public catalog entries yield bounded local artwork paths."""

import json
import unittest

from harness.asar import HarnessError
from harness.sts2_preview_catalog import capture


class PreviewCatalogTests(unittest.TestCase):
    def test_captures_only_reviewed_public_shapes_and_omits_missing_art(self):
        requests = []
        webp = b"RIFF\0\0\0\0WEBPfake"
        png = b"\x89PNG\r\n\x1a\nfake"

        def fetch(path, media, _limit, *, missing_ok=False):
            requests.append(path)
            if path.endswith("/cards.json"):
                return json.dumps([
                    {"id": "BANSHEES_CRY", "color": "necrobinder"},
                    {"id": "MISSING", "color": "defect"},
                    {"id": "../../secret", "color": "necrobinder"},
                    {"id": "NO", "color": "https://other.example"},
                ]).encode()
            if path.endswith("/enchantments.json"):
                return b'{"SHARP.title":"Sharp","../UNSAFE.title":"Not an icon"}'
            self.assertTrue(missing_ok)
            if path.endswith("/missing.webp"):
                return None
            return png if media == "image/png" else webp

        result = capture(fetch=fetch)
        self.assertEqual(result["portraits/necrobinder/banshees_cry.webp"], webp)
        self.assertEqual(result["layers/frame_attack_necrobinder.png"], png)
        self.assertEqual(result["layers/type_plaque_rare.png"], png)
        self.assertEqual(result["layers/enchantment_badge.png"], png)
        self.assertEqual(result["energy/necrobinder-text.webp"], webp)
        self.assertEqual(result["enchantments/sharp.png"], png)
        self.assertNotIn("portraits/defect/missing.webp", result)
        self.assertTrue(all(".." not in path and ":" not in path for path in requests))

    def test_non_image_body_is_rejected(self):
        def fetch(path, media, _limit, *, missing_ok=False):
            if path.endswith("/cards.json"):
                return b'[{"id":"BASH","color":"ironclad"}]'
            if path.endswith("/enchantments.json"):
                return b'{}'
            return b"Unexpected document"

        with self.assertRaisesRegex(HarnessError, "Invalid STS2 public preview image"):
            capture(fetch=fetch)
