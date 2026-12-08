"""Synthetic source fixtures for the offline renderer and badge assets."""

from io import BytesIO
import unittest
from unittest.mock import Mock, patch

from harness import main_preferences, spiresmith_assets as assets, ui_assets
from harness.asar import Archive, HarnessError, sha256
from tests.test_harness import synthetic_archive


def source_archive(sources):
    return Archive(synthetic_archive({name: source.encode() for name, source in sources.items()}))


class SpiresmithAssetsTests(unittest.TestCase):
    def setUp(self):
        paths = ui_assets.IMAGE_PATHS + ui_assets.INTENT_PATHS
        self.images = {path: ui_assets._data_uri(path.encode(), "image/" + path.rsplit(".", 1)[1])
                       for path in paths}
        legacy = {name: "\n".join(self.images[path] if path else "data:image/png;base64,YQ=="
                                  for path in layout)
                  for name, layout in assets.LEGACY_IMAGE_LAYOUT.items()}
        self.stylesheet = '\n\t@font-face{src:url(data:font/woff2;base64,YQ==)}'
        legacy[ui_assets.GLOBAL] = assets.KEYRUNE_IMPORT + self.stylesheet + assets.NEXT_FONT
        self.legacy = source_archive(legacy)
        self.tier_table = "const defaultTierLists = [\n" + "\n".join(
            f'  {{\n    uuid: "{uuid}",\n    author: "{author.title()}",\n    color: "{color}"\n  }},'
            for author, group in main_preferences.DEFAULT_TIERS.items()
            for color, uuid in group.items()
        ) + "\n];"
        self.source = {
            assets.CORE: self.tier_table,
            assets.MAIN: "\n".join(ui_assets.STATIC + path for path in ui_assets.IMAGE_PATHS
                                   if path != assets.HOVER_TIP and "/franchises/" not in path),
            assets.SHARED: assets.CHECK + "\n" + "\n".join(
                ui_assets.STATIC + path for path in ui_assets.IMAGE_PATHS if "/franchises/" in path),
            assets.GLOBAL: "\n".join(
                f"@import url('{ui_assets.STATIC + path}');" for path in ui_assets.CSS_PATHS
            ) + "\n" + assets.KEYRUNE_IMPORT + assets.NEXT_FONT,
            assets.OVERLAY: "\n".join((ui_assets.STATIC + assets.HOVER_TIP, assets.CHARACTER_ICON,
                                       ui_assets.INTENT_ANCHOR, assets.HOVER_BACKGROUND)),
            assets.TAB: assets.BADGE_URL_FUNCTION + "\nconst unrelatedArt = 'stone-background.webp';",
            "untouched.txt": "unchanged",
        }
        self.addCleanup(patch.stopall)
        patch.object(assets, "LEGACY_ENTRY_HASHES", {name: sha256(source.encode())
                                                   for name, source in legacy.items()}).start()
        self.badges = {tier: b"RIFF\x04\x00\x00\x00WEBP" + tier.encode()
                       for tier in assets.BADGES}
        patch.object(assets, "BADGES", {tier: (len(data), sha256(data))
                                       for tier, data in self.badges.items()}).start()
        self.download = Mock(side_effect=lambda tier, size: self.badges[tier])

    def test_preserves_existing_replacements_and_embeds_fixed_renderer_assets(self):
        original = source_archive(self.source)
        previous = {assets.CORE: (self.tier_table + "\n// pinned Core replacement").encode(),
                    assets.MAIN: (self.source[assets.MAIN] + "\n// other renderer change").encode()}
        replacement = assets.patch_assets(original, previous, self.legacy, download_badge=self.download)
        rewritten = Archive(original.rewrite(replacement))
        self.assertEqual(replacement[assets.CORE], previous[assets.CORE])
        self.assertIn(b"// other renderer change", rewritten.read(assets.MAIN))
        self.assertNotIn(b"data:image", previous[assets.MAIN])
        self.assertEqual(rewritten.read("untouched.txt"), b"unchanged")
        for path, uri in self.images.items():
            with self.subTest(path=path):
                self.assertTrue(any(uri.encode() in entry for entry in replacement.values()))
                self.assertFalse(any((ui_assets.STATIC + path).encode() in entry for entry in replacement.values()))
        self.assertIn(assets.TEXT_CHECK.encode(), replacement[assets.SHARED])
        self.assertIn(assets.OPAQUE_HOVER_BACKGROUND.encode(), replacement[assets.OVERLAY])
        self.assertIn((assets.KEYRUNE_IMPORT + self.stylesheet).encode(), replacement[assets.GLOBAL])
        for tier, raw in self.badges.items():
            self.assertIn(ui_assets._data_uri(raw, "image/webp").encode(), replacement[assets.TAB])
        self.assertIn(b"stone-background.webp", replacement[assets.TAB])
        self.assertNotIn(assets.BADGE_URL_FUNCTION.encode(), replacement[assets.TAB])
        self.assertEqual(self.download.call_count, 7)

    def test_mismatched_defaults_legacy_entries_and_render_anchors_fail_before_download(self):
        stale = Archive(self.legacy.rewrite({ui_assets.SHARED: b"wrong legacy renderer"}))
        for source, legacy in (
            ({**self.source, assets.CORE: self.tier_table.replace('color: "ironclad"', 'color: "wrong"')}, self.legacy),
            ({**self.source, assets.TAB: assets.BADGE_URL_FUNCTION * 2}, self.legacy),
            (self.source, stale),
        ):
            with self.assertRaises(HarnessError):
                assets.patch_assets(source_archive(source), {}, legacy, download_badge=self.download)
        self.download.assert_not_called()

    def test_badge_asset_transport_and_body_are_pinned(self):
        size, _ = assets.BADGES["1"]
        opener = Mock()
        with self.assertRaises(HarnessError):
            assets._download_badge("../1", size, opener=opener)
        opener.open.assert_not_called()

        class Reply(BytesIO):
            status = 200
            headers = {"Content-Type": "image/webp"}

            def geturl(self):
                return "https://different.example/badge-1.webp"

        opener.open.return_value = Reply(self.badges["1"])
        with self.assertRaises(HarnessError):
            assets._download_badge("1", size, opener=opener)
        with self.assertRaises(HarnessError):
            assets.patch_assets(source_archive(self.source), {}, self.legacy,
                                download_badge=lambda tier, size: self.badges[tier][:-1] + b"X")


if __name__ == "__main__":
    unittest.main()
