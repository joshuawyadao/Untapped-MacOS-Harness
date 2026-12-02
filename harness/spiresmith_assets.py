"""Carry the verified offline renderer assets into the 3.13.1 companion."""

import json
import re
import time
import urllib.request
from pathlib import Path

from . import main_preferences, ui_assets
from .asar import HarnessError, sha256


CORE = "dist/main/chunks/Core-Ddwugkl6.js"
MAIN = "dist/renderer/assets/Main-CaBmpjV-.js"
SHARED = "dist/renderer/assets/index.esm-CZJHte5Q.js"
GLOBAL = "dist/renderer/assets/index-C1JNzoJV.js"
OVERLAY = "dist/renderer/assets/Sts2Overlay-tzKa_SjM.js"
TAB = "dist/renderer/assets/UntappedTabIcon-B4L-KB4L.js"

# The same renderer entries are retained by the legacy UI, login and full-screen layers.
LEGACY_ENTRY_HASHES = {
    ui_assets.MAIN: "dcf8892471eee330e13cf8666d96f1a9fbbb682d54eea3f12038f2af37f7dab2",
    ui_assets.SHARED: "5092a8530eeab34426901a5badb48ed77b16dec95361223471b88dea73f30241",
    ui_assets.GLOBAL: "f66b724e18f90fb8d62269434eea9840de4b2047c3b307d979df0ee822756325",
    ui_assets.OVERLAY: "7a332bb10713d803cfd993df0347c1fef085b5f79e92e4634dd2717d9d2e7f63",
}
CHARACTER_PATHS = {
    name: f"untapped-companion/sts2/icon_{name}.webp" for name in ui_assets.CHARACTERS
}
HOVER_TIP = "untapped-companion/sts2/sts2-hover-tip.webp"

# In order of the data URIs in each exact pinned entry. None marks unrelated vendor art.
LEGACY_IMAGE_LAYOUT = {
    ui_assets.MAIN: (None, None, *CHARACTER_PATHS.values(),
                     "untapped-companion/snap/snap_icon.webp",
                     "untapped-companion/sts2/sts2-logo.webp",
                     "untapped-companion/sts2/sts2-key-art.webp"),
    ui_assets.SHARED: (None, *(path for path in ui_assets.IMAGE_PATHS
                               if path.startswith("react-components/franchises/"))),
    ui_assets.OVERLAY: (*ui_assets.INTENT_PATHS, HOVER_TIP, *CHARACTER_PATHS.values()),
}
IMAGE_URI = re.compile(r"data:image/(?:png|webp);base64,[A-Za-z0-9+/]+={0,2}")
KEYRUNE_IMPORT = "@import url('https://cdn.jsdelivr.net/npm/keyrune@latest/css/keyrune.css');"
NEXT_FONT = '\n\n\t@font-face {\n\t\tfont-family: "YgoMatrix";'
CHARACTER_ICON = '`https://static.untapped.gg/untapped-companion/sts2/icon_${currentColor}.webp`'
CHECK = 'React.createElement(Check, { className: "fal fa-check", color: checkColor, disabled })'
TEXT_CHECK = 'React.createElement(Check, { color: checkColor, disabled, "aria-hidden": true, children: "✓" })'
HOVER_BACKGROUND = 'const HoverTipBackground = qe.div`\n\tposition: absolute;'
OPAQUE_HOVER_BACKGROUND = ('const HoverTipBackground = qe.div`\n\tbackground-color: #161a1d;'
                           '\n\tborder: 1px solid #a99465;\n\tborder-radius: 8px;\n\tposition: absolute;')
TIER_DEFAULTS = re.compile(r"const defaultTierLists = \[\n(.*?)\n\];", re.DOTALL)
TIER_ROW = re.compile(r'\{\s+uuid: "([0-9a-f-]+)",\s+author: "([A-Za-z]+)",\s+color: "([a-z]+)"\s+\}')
BADGE_ROOT = ui_assets.STATIC + "untapped-companion/sts2/spiresmith/"
BADGE_URL_FUNCTION = ('function getSpiresmithBadgeUrl(tier) {\n'
                      '  return `${SPIRESMITH_ASSET_BASE_URL}/badge-${tier}.webp`;\n}')
BADGES = {
    "1": (5450, "ba37ce2d24254e51dea85e794447fa712c37fb908c798b31a77322d934c4e30c"),
    "2": (10662, "1d5a4876d61ea4545987c298ca2ea1d9ee14f3e6cf68f2c933ee5b3c4969cf70"),
    "3": (10664, "b37464c60e0c0597e9213ad75c365332cd1de5ca7308d2b0f6907aeea2091b18"),
    "4": (34184, "6754bbd7b3cb9b6107fd0f1757d284041faa940482a5a7cc218c8f510cdab3dc"),
    "5": (44520, "f69093ade1be30d336f7fe2d3e6b898b7c00437593d5946e51ecd384d752637f"),
    "6": (58048, "7309bec963b431d94a95e60390fa432855e215fc3c29ecf649822748fe5c498e"),
    "slot": (2980, "a5232cc9e569b35937680576c05cc17241c7b8b031dd09811f1f137631e6be20"),
}


def _verified_legacy_entries(archive):
    contents = {}
    for name, expected in LEGACY_ENTRY_HASHES.items():
        raw = archive.read(name)
        if sha256(raw) != expected:
            raise HarnessError("Legacy offline UI asset entry does not match its pin")
        contents[name] = raw.decode("utf-8")
    return contents


def _legacy_images(contents):
    images = {}
    for name, layout in LEGACY_IMAGE_LAYOUT.items():
        uris = IMAGE_URI.findall(contents[name])
        if len(layout) != len(uris):
            raise HarnessError("Legacy offline image layout changed")
        for path, uri in zip(layout, uris):
            if path is None:
                continue
            media = "webp" if path.endswith(".webp") else "png"
            if not uri.startswith(f"data:image/{media};base64,") or images.get(path, uri) != uri:
                raise HarnessError("Legacy offline image did not match its expected slot")
            images[path] = uri
    if images.keys() != set(ui_assets.IMAGE_PATHS + ui_assets.INTENT_PATHS):
        raise HarnessError("Legacy offline image set is incomplete")
    return images


def _legacy_stylesheet(source):
    if source.count(KEYRUNE_IMPORT) != 1 or source.count(NEXT_FONT) != 1:
        raise HarnessError("Legacy embedded stylesheet anchors changed")
    css = source.split(KEYRUNE_IMPORT, 1)[1].split(NEXT_FONT, 1)[0]
    if (not css or len(css) > ui_assets.MAX_TOTAL or "`" in css or "${" in css or "@import" in css
            or re.search(r'url\((?!["\']?data:)', css)):
        raise HarnessError("Legacy embedded stylesheet has an unsupported dependency")
    return css


def _verify_default_tiers(core):
    tables = TIER_DEFAULTS.findall(core)
    if len(tables) != 1:
        raise HarnessError("3.13.1 bundled Tier defaults are unavailable")
    rows = TIER_ROW.findall(tables[0])
    defaults = {(author.lower(), color): uuid for uuid, author, color in rows}
    if len(defaults) != len(rows) or any(
        defaults.get((author, color)) != uuid
        for author, group in main_preferences.DEFAULT_TIERS.items()
        for color, uuid in group.items()
    ):
        raise HarnessError("3.13.1 bundled Tier defaults differ from saved preference defaults")


def _download_badge(tier, size, *, opener=None):
    if tier not in BADGES or size != BADGES[tier][0]:
        raise HarnessError("Public Spiresmith asset is outside the fixed allowlist")
    url = BADGE_ROOT + f"badge-{tier}.webp"
    opener = opener or urllib.request.build_opener(urllib.request.ProxyHandler({}), ui_assets._NoRedirect())
    request = urllib.request.Request(url, headers={"Accept": "image/webp", "User-Agent": "curl/8.7.1"})
    with opener.open(request, timeout=10) as response:
        media = response.headers.get("Content-Type", "").split(";", 1)[0].strip().lower()
        if response.geturl() != url or response.status != 200 or media != "image/webp":
            raise HarnessError("Unexpected public Spiresmith badge response")
        return response.read(size + 1)


def _patch_score_badges(source, download):
    if source.count(BADGE_URL_FUNCTION) != 1:
        raise HarnessError("3.13.1 Spiresmith badge art reference changed")
    start = time.monotonic()
    images = {}
    for tier, (size, expected) in BADGES.items():
        raw = download(tier, size)
        if len(raw) != size or not raw.startswith(b"RIFF") or raw[8:12] != b"WEBP" or sha256(raw) != expected:
            raise HarnessError("Public Spiresmith badge does not match its pin")
        if time.monotonic() - start > ui_assets.MAX_SECONDS:
            raise HarnessError("Spiresmith badge preparation deadline exceeded")
        images[tier] = ui_assets._data_uri(raw, "image/webp")
    resolver = (
        "const harnessSpiresmithBadgeImages = Object.freeze(" + json.dumps(images, separators=(",", ":")) + ");\n"
        "function getSpiresmithBadgeUrl(tier) {\n"
        '  return Object.hasOwn(harnessSpiresmithBadgeImages, tier) ? harnessSpiresmithBadgeImages[tier] : "";\n}'
    )
    return ui_assets._replace_once(source, BADGE_URL_FUNCTION, resolver)


def patch_assets(archive, replacements, legacy_archive, *, download_badge=_download_badge):
    """Return merged entry replacements without mutating either input archive."""
    def current(name):
        return (replacements[name] if name in replacements else archive.read(name)).decode("utf-8")

    _verify_default_tiers(current(CORE))
    legacy = _verified_legacy_entries(legacy_archive)
    images = _legacy_images(legacy)
    contents = {name: current(name) for name in (MAIN, SHARED, GLOBAL, OVERLAY, TAB)}
    for path in ui_assets.IMAGE_PATHS:
        url = ui_assets.STATIC + path
        targets = [name for name in (MAIN, SHARED, OVERLAY) if url in contents[name]]
        if len(targets) != 1:
            raise HarnessError("3.13.1 offline image reference changed")
        target = targets[0]
        contents[target] = ui_assets._replace_once(contents[target], url, images[path])

    characters = {name: images[path] for name, path in CHARACTER_PATHS.items()}
    intents = {Path(path).stem: images[path] for path in ui_assets.INTENT_PATHS}
    overlay = ui_assets._replace_once(contents[OVERLAY], CHARACTER_ICON,
                                     "(" + json.dumps(characters) + ')[currentColor] || ""')
    overlay = ui_assets._replace_once(overlay, ui_assets.INTENT_ANCHOR,
                                     "(" + json.dumps(intents) + ")[assetName]")
    contents[OVERLAY] = ui_assets._replace_once(overlay, HOVER_BACKGROUND, OPAQUE_HOVER_BACKGROUND)
    contents[SHARED] = ui_assets._replace_once(contents[SHARED], CHECK, TEXT_CHECK)

    css = _legacy_stylesheet(legacy[ui_assets.GLOBAL])
    source = contents[GLOBAL]
    for path in ui_assets.CSS_PATHS:
        source = ui_assets._replace_once(source, "@import url('" + ui_assets.STATIC + path + "');", "")
    contents[GLOBAL] = ui_assets._replace_once(source, KEYRUNE_IMPORT, KEYRUNE_IMPORT + css)
    contents[TAB] = _patch_score_badges(contents[TAB], download_badge)
    return {**replacements, **{name: source.encode("utf-8") for name, source in contents.items()}}
