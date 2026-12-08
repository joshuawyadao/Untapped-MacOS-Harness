"""Check that public catalog entries yield bounded local artwork paths."""

import json
import unittest
from unittest.mock import MagicMock, Mock, patch

from harness.asar import HarnessError
from harness import sts2_preview_catalog as catalog


class PreviewCatalogTests(unittest.TestCase):
    def test_captures_only_reviewed_public_shapes_and_omits_missing_art(self):
        requests = []
        webp = b"RIFF\0\0\0\0WEBPfake"
        png = b"\x89PNG\r\n\x1a\nfake"

        def fetch(path, media, _limit, *, deadline, missing_ok=False):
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

        result = catalog.capture(fetch=fetch)
        self.assertEqual(result["portraits/necrobinder/banshees_cry.webp"], webp)
        self.assertEqual(result["layers/frame_attack_necrobinder.png"], png)
        self.assertEqual(result["layers/type_plaque_rare.png"], png)
        self.assertEqual(result["layers/enchantment_badge.png"], png)
        self.assertEqual(result["energy/necrobinder-text.webp"], webp)
        self.assertEqual(result["enchantments/sharp.png"], png)
        self.assertNotIn("portraits/defect/missing.webp", result)
        self.assertTrue(all(".." not in path and ":" not in path for path in requests))

    def test_non_image_body_is_rejected(self):
        def fetch(path, media, _limit, *, deadline, missing_ok=False):
            if path.endswith("/cards.json"):
                return b'[{"id":"BASH","color":"ironclad"}]'
            if path.endswith("/enchantments.json"):
                return b'{}'
            return b"Unexpected document"

        with self.assertRaisesRegex(HarnessError, "Invalid STS2 public preview image"):
            catalog.capture(fetch=fetch)

    def test_late_catalog_stops_before_the_next_request(self):
        clock = 0.0

        def late_catalog(*args, **kwargs):
            nonlocal clock
            clock = 101.0
            return b'[{"id":"BASH","color":"ironclad"}]'

        fetch = Mock(side_effect=late_catalog)
        with patch.object(catalog.time, "monotonic", side_effect=lambda: clock):
            with self.assertRaisesRegex(HarnessError, "preparation deadline exceeded"):
                catalog.capture(fetch=fetch)
        fetch.assert_called_once_with(catalog._CARDS, "application/json", catalog._MAX_CATALOG,
                                      deadline=100.0, missing_ok=False)

    def test_last_image_arriving_after_deadline_cannot_complete_pack(self):
        clock = 0.0
        portrait = "ironclad/bash.webp"

        def fetch(path, media, limit, *, deadline=None, missing_ok=False):
            nonlocal clock
            if path.endswith("/cards.json"):
                return b'[{"id":"BASH","color":"ironclad"}]'
            if path.endswith("/enchantments.json"):
                return b"{}"
            clock = 101.0
            return b"RIFF\0\0\0\0WEBPfixture"

        with patch.object(catalog.time, "monotonic", side_effect=lambda: clock), \
                patch.object(catalog, "_paths", return_value={
                    f"portraits/{portrait}": f"art/card_portraits/256x/{portrait}",
                }):
            with self.assertRaisesRegex(HarnessError, "preparation deadline exceeded"):
                catalog.capture(fetch=fetch)

    def test_response_body_reads_share_the_elapsed_deadline(self):
        clock = 0.0
        path = "art/card_portraits/256x/ironclad/bash.webp"
        opener = Mock()
        response = opener.open.return_value = MagicMock()
        response.__enter__.return_value = response
        response.geturl.return_value = catalog._HOST + path
        response.status = 200
        response.headers.get_content_type.return_value = "image/webp"
        read_times = iter((98.0, 101.0))

        def chunk(_size):
            nonlocal clock
            clock = next(read_times)
            return b"more data"

        response.read1.side_effect = chunk
        with patch.object(catalog.time, "monotonic", side_effect=lambda: clock), \
                patch.object(catalog.urllib.request, "build_opener", return_value=opener):
            with self.assertRaisesRegex(HarnessError, "preparation deadline exceeded"):
                catalog._fetch(path, "image/webp", 512, deadline=100.0)
        self.assertEqual(opener.open.call_args.kwargs["timeout"], 8)
        self.assertEqual([item.args[0] for item in response.fp.raw._sock.settimeout.call_args_list], [8, 2])
