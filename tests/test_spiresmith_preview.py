"""Offline Spiresmith card preview regressions using original synthetic data."""

import json
import shutil
import subprocess
import unittest

from harness import spiresmith_preview as preview
from harness.asar import HarnessError


PORTRAIT = "portraits/necrobinder/banshees_cry.webp"
FRAME = "layers/frame_attack_necrobinder.png"
ENERGY = "energy/necrobinder-text.webp"
ENCHANTMENT = "enchantments/sharp.png"
AVAILABLE = (PORTRAIT, FRAME, ENERGY, ENCHANTMENT)


def fixtures():
    tab = "\n".join([preview.TAB_ART, *(old for old, _ in preview.TAB_REWRITES)])
    overlay = "\n".join(old for old, _ in preview.OVERLAY_REWRITES)
    return tab, overlay


class SpiresmithPreviewTests(unittest.TestCase):
    def test_preview_uses_packed_art_and_fallbacks_without_remote_image_urls(self):
        tab, overlay = preview.patch_preview(*fixtures(), AVAILABLE)
        self.assertIn('new URL("./harness-sts2-preview/", import.meta.url)', tab)
        self.assertIn(json.dumps(sorted(AVAILABLE), separators=(",", ":")), tab)
        self.assertNotIn("https://sts2json.untapped.gg/art/", tab + overlay)
        self.assertIn(".filter(Boolean)", tab)
        self.assertIn("harnessPreviewAssetUrl, g as getCardArtUrl", overlay)
        self.assertIn('"data-harness-preview-frame"', overlay)
        self.assertIn('"data-harness-preview-portrait"', overlay)
        self.assertIn('"data-harness-preview-energy"', overlay)
        self.assertIn('"data-harness-preview-enchantment"', overlay)
        self.assertIn("href ? jsxRuntimeExports.jsx", overlay)
        self.assertNotIn("url(undefined)", overlay)

    @unittest.skipUnless(shutil.which("node"), "Node.js required for real resolver evaluation")
    def test_exact_asset_manifest_and_shared_256_portrait_lookup(self):
        source = preview._asset_resolver(AVAILABLE) + preview.LOCAL_ART + '''
console.log(JSON.stringify([
    getCardArtUrl("necrobinder", "BANSHEES_CRY", 512),
    getCardArtUrl("necrobinder", "BANSHEES_CRY", 256),
    getCardArtUrl("necrobinder", "UNPACKED", 256),
    getCardArtUrl("necrobinder", "BANSHEES_CRY", 1024),
    harnessPreviewAssetUrl("layers/frame_attack_necrobinder.png"),
    harnessPreviewAssetUrl("layers/constructor"),
    harnessPreviewAssetUrl("layers/../layers/frame_attack_necrobinder.png")
]));
'''
        result = subprocess.run(["node", "--input-type=module"], input=source, text=True,
                                capture_output=True, check=True, timeout=5)
        values = json.loads(result.stdout)
        self.assertTrue(values[0].startswith("file:///"))
        self.assertTrue(values[0].endswith("/harness-sts2-preview/" + PORTRAIT))
        self.assertEqual(values[0], values[1])
        self.assertEqual(values[2:4], [None, None])
        self.assertTrue(values[4].endswith("/harness-sts2-preview/" + FRAME))
        self.assertEqual(values[5:], [None, None])

    def test_changed_anchors_and_unsafe_asset_paths_fail_closed(self):
        tab, overlay = fixtures()
        for path in ("../secret.png", "layers/../secret.png", "layers/a.png?x",
                     "layers/evil%2f.png", "https://outside.example/layer.png"):
            with self.subTest(path=path), self.assertRaises(HarnessError):
                preview.patch_preview(tab, overlay, (*AVAILABLE, path))
        for old in (preview.TAB_ART, preview.TAB_REWRITES[0][0]):
            with self.subTest(old=old), self.assertRaises(HarnessError):
                preview.patch_preview(tab.replace(old, ""), overlay, AVAILABLE)
        duplicate = overlay + "\n" + preview.OVERLAY_REWRITES[0][0]
        with self.assertRaises(HarnessError):
            preview.patch_preview(tab, duplicate, AVAILABLE)


if __name__ == "__main__":
    unittest.main()
