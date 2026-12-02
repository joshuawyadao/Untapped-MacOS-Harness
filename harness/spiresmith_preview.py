"""Rewrite the pinned renderer's card-preview art to packed local assets."""

from collections.abc import Collection
import json
import re

from .asar import HarnessError
from .ui_assets import _replace_once


ASSET_PATH = re.compile(
    r"(?:portraits/[a-z0-9_-]+/[a-z0-9_-]+\.webp|layers/[a-z0-9_-]+\.png|"
    r"energy/[a-z0-9_-]+-text\.webp|enchantments/[a-z0-9_-]+\.png)"
)
TAB_ART = '''function getCardArtUrl(color, id, width) {
  return `https://sts2json.untapped.gg/art/card_portraits/${width}x/${color}/${id.toLowerCase()}.webp`;
}'''
LOCAL_ART = '''function getCardArtUrl(color, id, width) {
  if (typeof color !== "string" || typeof id !== "string" || (width !== 256 && width !== 512)) return void 0;
  return harnessPreviewAssetUrl(`portraits/${color.toLowerCase()}/${id.toLowerCase()}.webp`);
}'''
TAB_REWRITES = (
    ('(cardId) => getCardArtUrl(tierList.color ?? "colorless", cardId, 256)\n                ),',
     '(cardId) => getCardArtUrl(tierList.color ?? "colorless", cardId, 256)\n                ).filter(Boolean),'),
    ("  getCardArtUrl as g,", "  harnessPreviewAssetUrl,\n  getCardArtUrl as g,"),
)

OVERLAY_REWRITES = (
    ("import { g as getCardArtUrl,", "import { harnessPreviewAssetUrl, g as getCardArtUrl,"),
    ("  return /* @__PURE__ */ jsxRuntimeExports.jsxs(\n    ItemTile,",
     '''  const portrait = cardData ? getCardArtUrl(cardData.color, cardState.id, 256) : void 0;
  return /* @__PURE__ */ jsxRuntimeExports.jsxs(
    ItemTile,'''),
    ("        cardData ? /* @__PURE__ */ jsxRuntimeExports.jsx(\n          RowArt,",
     "        portrait ? /* @__PURE__ */ jsxRuntimeExports.jsx(\n          RowArt,"),
    ('style: { backgroundImage: `url(${getCardArtUrl(cardData.color, cardState.id, 256)})` }',
     'style: { backgroundImage: `url("${portrait}")` }'),
    ('''function EnchantmentIcon({ id, size = 16 }) {
  return /* @__PURE__ */ jsxRuntimeExports.jsx(
    EnchantIcon,
    {
      style: { width: size, height: size },
      src: getEnchantIconUrl(id),
      onError: (e) => {
        if (e.currentTarget.src !== MISSING_ENCHANT_ICON) {
          e.currentTarget.src = MISSING_ENCHANT_ICON;
        }
      }
    }
  );
}''',
     '''function EnchantmentIcon({ id, size = 16 }) {
  const src = getEnchantIconUrl(id);
  return src ? jsxRuntimeExports.jsx(EnchantIcon, { style: { width: size, height: size }, src, alt: "" })
    : jsxRuntimeExports.jsx("span", {
      role: "img", "aria-label": "Enchantment", style: { color: "#e3a8ff", fontSize: size }, children: "✦"
    });
}'''),
    ('''function getEnchantIconUrl(id) {
  return `https://sts2json.untapped.gg/art/enchantments/${id.toLowerCase()}.webp`;
}
const MISSING_ENCHANT_ICON = getEnchantIconUrl("missing_enchantment");''',
     '''function getEnchantIconUrl(id) {
  return typeof id === "string" ? harnessPreviewAssetUrl(`enchantments/${id.toLowerCase()}.png`) : void 0;
}'''),
    ('''  return /* @__PURE__ */ jsxRuntimeExports.jsx(Container$4, { children: /* @__PURE__ */ jsxRuntimeExports.jsxs("svg", { viewBox: "0 0 747 955", width: "100%", xmlns: "http://www.w3.org/2000/svg", children: [''',
     '''  const portrait = getCardArtUrl(cardData.color, cardData.id, 512);
  const hasFrame = !!getCardLayerUrl(frame);
  const plaque = getCardLayerUrl(`type_plaque_${rarity}`);
  const enchantmentUrl = getEnchantIconUrl(enchantment);
  const artRect = isAncient ? ANCIENT_ART_RECT : ART_RECT;
  return /* @__PURE__ */ jsxRuntimeExports.jsx(Container$4, { children: /* @__PURE__ */ jsxRuntimeExports.jsxs("svg", { viewBox: "0 0 747 955", width: "100%", xmlns: "http://www.w3.org/2000/svg", children: [
    hasFrame ? null : jsxRuntimeExports.jsx("rect", {
      "data-harness-preview-frame": true, x: 68, y: 64, width: 611, height: 828, rx: 50,
      fill: BACKGROUND_COLORS[color] ?? BACKGROUND_COLORS.colorless,
      stroke: getRarityColor(cardData.rarity), strokeWidth: 11
    }),'''),
    ('''    /* @__PURE__ */ jsxRuntimeExports.jsx(
      "image",
      {
        href: getCardArtUrl(cardData.color, cardData.id, 512),
        ...isAncient ? ANCIENT_ART_RECT : ART_RECT,
        preserveAspectRatio: "xMidYMid slice",
        clipPath: isAncient ? `url(#${clipId})` : void 0
      }
    ),''',
     '''    portrait ? jsxRuntimeExports.jsx("image", {
      href: portrait, ...artRect, preserveAspectRatio: "xMidYMid slice",
      clipPath: isAncient ? `url(#${clipId})` : void 0
    }) : jsxRuntimeExports.jsx("rect", {
      "data-harness-preview-portrait": true, ...artRect, rx: 28,
      fill: "#242730", stroke: "#70666c", strokeWidth: 4
    }),'''),
    ('''].map((layer) => /* @__PURE__ */ jsxRuntimeExports.jsx("image", { href: getCardLayerUrl(layer), width: "747", height: "955" }, layer)),''',
     '''].map((layer) => renderHarnessPreviewLayer(layer, { width: "747", height: "955" })),'''),
    ('''isAncient ? /* @__PURE__ */ jsxRuntimeExports.jsx("image", { href: getCardLayerUrl("flame_ancient"), x: "339", y: "4.8", width: "69", height: "95.5" }) : null,''',
     '''isAncient ? renderHarnessPreviewLayer("flame_ancient", { x: "339", y: "4.8", width: "69", height: "95.5" }) : null,'''),
    ('''          borderImageSource: `url(${getCardLayerUrl(`type_plaque_${rarity}`)})`,
          backgroundImage: `url(${getCardLayerUrl(`type_plaque_${rarity}`)})`''',
     '''          borderImageSource: plaque ? `url("${plaque}")` : "none",
          backgroundImage: plaque ? `url("${plaque}")` : "linear-gradient(#46404a, #282630)",
          ...(!plaque ? { border: "1px solid #a89478", borderRadius: "6px" } : {})'''),
    ('''          /* @__PURE__ */ jsxRuntimeExports.jsx("image", { href: getCardLayerUrl("enchantment_badge"), width: "143", height: "107" }),
          /* @__PURE__ */ jsxRuntimeExports.jsx(
            "image",
            {
              href: `https://sts2json.untapped.gg/art/enchantments/${enchantment.toLowerCase()}.png`,
              x: "27.74",
              y: "17.87",
              width: "69.5",
              height: "69.34"
            }
          )''',
     '''          renderHarnessPreviewLayer("enchantment_badge", { width: "143", height: "107" }),
          enchantmentUrl ? jsxRuntimeExports.jsx("image", {
            href: enchantmentUrl, x: "27.74", y: "17.87", width: "69.5", height: "69.34"
          }) : jsxRuntimeExports.jsx("path", {
            "data-harness-preview-enchantment": true, d: "M62 19 L90 52 L62 85 L34 52 Z",
            fill: "#e3a8ff", stroke: "#5d346c", strokeWidth: 4
          })'''),
    ('''      for (let icon = 0; icon < count; icon++) {
        elements.push(
          /* @__PURE__ */ jsxRuntimeExports.jsx(
            EnergyIcon,
            {
              src: `https://sts2json.untapped.gg/art/energy/${isStar ? "star" : color}-text.webp`
            },
            `${index}-${icon}`
          )
        );
      }''',
     '''      const src = harnessPreviewAssetUrl(`energy/${isStar ? "star" : color}-text.webp`);
      const label = isStar ? "Star" : "Energy";
      for (let icon = 0; icon < count; icon++) {
        const key = `${index}-${icon}`;
        elements.push(src ? jsxRuntimeExports.jsx(EnergyIcon, { src, alt: label }, key)
          : jsxRuntimeExports.jsx("span", {
            "data-harness-preview-energy": true, role: "img", "aria-label": label,
            style: { color: "#f9d57e", marginInline: "1px" }, children: isStar ? "★" : "◆"
          }, key));
      }'''),
    ('''function getCardLayerUrl(name) {
  return `https://sts2json.untapped.gg/art/card_layers/${name}.png`;
}''',
     '''function getCardLayerUrl(name) {
  return harnessPreviewAssetUrl(`layers/${name}.png`);
}
function renderHarnessPreviewLayer(name, props) {
  const href = getCardLayerUrl(name);
  return href ? jsxRuntimeExports.jsx("image", { ...props, href }, name) : null;
}'''),
)


def _asset_resolver(available: Collection[str]) -> str:
    if any(not isinstance(path, str) or not ASSET_PATH.fullmatch(path) for path in available):
        raise HarnessError("Unsafe Spiresmith preview asset path")
    assets = json.dumps(sorted(set(available)), separators=(",", ":"))
    return (
        'const harnessPreviewAssetRoot = new URL("./harness-sts2-preview/", import.meta.url).href;\n'
        "const harnessPreviewAssets = new Set(" + assets + ");\n"
        "function harnessPreviewAssetUrl(path) {\n"
        "  return harnessPreviewAssets.has(path) ? harnessPreviewAssetRoot + path : void 0;\n"
        "}\n"
    )


def patch_preview(tab_source: str, overlay_source: str, available: Collection[str]) -> tuple[str, str]:
    """Add local art paths and readable fallbacks without changing scoring or cards."""
    tab_source = _replace_once(tab_source, TAB_ART, _asset_resolver(available) + LOCAL_ART)
    for old, new in TAB_REWRITES:
        tab_source = _replace_once(tab_source, old, new)
    for old, new in OVERLAY_REWRITES:
        overlay_source = _replace_once(overlay_source, old, new)
    return tab_source, overlay_source
