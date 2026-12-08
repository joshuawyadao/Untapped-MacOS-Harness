"""Capture STS2 public preview images for the private pilot at preparation time."""

import json
import re
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from itertools import islice

from .asar import HarnessError
from .ui_assets import _NoRedirect


_HOST = "https://sts2json.untapped.gg/"
_CARDS = "data/public/latest/eng/cards.json"
_ENCHANTMENTS = "data/public/latest/eng/localization/enchantments.json"
_MAX_CATALOG = 2 * 1024 * 1024
_MAX_IMAGE = 512 * 1024
_MAX_PACK = 32 * 1024 * 1024
_MAX_SECONDS = 100
_IO_TIMEOUT = 8
_WORKERS = 8
_CARD_COLORS = {"ironclad", "silent", "regent", "necrobinder", "defect", "fool", "colorless"}
_PORTRAIT_COLORS = _CARD_COLORS | {"curse", "event", "quest", "status", "token"}
_MATERIALS = {"common", "uncommon", "rare", "event", "status", "quest", "curse"}
_SLUG = re.compile(r"[A-Z][A-Z0-9_]{0,79}")


def _remaining(deadline):
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise HarnessError("Spiresmith preview preparation deadline exceeded")
    return remaining


def _fetch(path, media, limit, *, deadline, missing_ok=False):
    url = _HOST + path
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect())
    request = urllib.request.Request(url, headers={"Accept": media, "User-Agent": "curl/8.7.1"})
    try:
        with opener.open(request, timeout=min(_IO_TIMEOUT, _remaining(deadline))) as response:
            if response.geturl() != url or response.status != 200 or response.headers.get_content_type() != media:
                raise HarnessError("Unexpected STS2 public preview response")
            # Shorten the underlying socket timeout after each read so a
            # response that keeps sending bytes cannot renew the elapsed budget.
            data = bytearray()
            while len(data) <= limit:
                timeout = min(_IO_TIMEOUT, _remaining(deadline))
                try:
                    response.fp.raw._sock.settimeout(timeout)
                except AttributeError:
                    pass
                chunk = response.read1(min(65536, limit + 1 - len(data)))
                if not chunk:
                    break
                data.extend(chunk)
    except urllib.error.HTTPError as error:
        with error:
            _remaining(deadline)
            if missing_ok and error.code == 404 and error.geturl() == url:
                return None
        raise HarnessError("STS2 public preview request failed") from error
    except OSError as error:
        _remaining(deadline)
        raise HarnessError("STS2 public preview request failed") from error
    _remaining(deadline)
    if not 0 < len(data) <= limit:
        raise HarnessError("STS2 public preview response exceeds its size limit")
    return bytes(data)


def _paths(cards, enchantments):
    if not isinstance(cards, list) or not 0 < len(cards) <= 1200 or not isinstance(enchantments, dict):
        raise HarnessError("Unexpected STS2 public preview catalog shape")
    paths = {}
    for card in cards:
        if not isinstance(card, dict):
            raise HarnessError("Unexpected STS2 public card definition")
        key, color = card.get("id"), card.get("color")
        if isinstance(key, str) and _SLUG.fullmatch(key) and isinstance(color, str) and color in _PORTRAIT_COLORS:
            name = f"{color}/{key.lower()}.webp"
            paths[f"portraits/{name}"] = f"art/card_portraits/256x/{name}"

    layers = {"frame_quest", "banner_ancient", "cost_star", "flame_ancient", "enchantment_badge"}
    for shape in ("attack", "skill", "power"):
        layers.add(f"frame_ancient_{shape}")
        layers.update(f"frame_{shape}_{color}" for color in _CARD_COLORS | {"curse"})
        layers.update(f"border_{shape}_{material}" for material in _MATERIALS)
    layers.update(f"banner_{material}" for material in _MATERIALS)
    layers.update(f"type_plaque_{material}" for material in _MATERIALS)
    layers.update(f"cost_{color}" for color in _CARD_COLORS)
    paths.update({f"layers/{name}.png": f"art/card_layers/{name}.png" for name in layers})
    paths.update({f"energy/{color}-text.webp": f"art/energy/{color}-text.webp"
                  for color in _CARD_COLORS | {"star"}})
    for key in enchantments:
        name, _, suffix = key.partition(".")
        if suffix == "title" and _SLUG.fullmatch(name):
            name = name.lower()
            paths[f"enchantments/{name}.png"] = f"art/enchantments/{name}.png"
    return paths


def capture(*, fetch=_fetch):
    deadline = time.monotonic() + _MAX_SECONDS

    def fetch_within_budget(path, media, limit, *, missing_ok=False):
        _remaining(deadline)
        data = fetch(path, media, limit, deadline=deadline, missing_ok=missing_ok)
        _remaining(deadline)
        return data

    catalogs = [fetch_within_budget(path, "application/json", _MAX_CATALOG) for path in (_CARDS, _ENCHANTMENTS)]
    try:
        cards, enchantments = map(json.loads, catalogs)
    except (ValueError, RecursionError) as error:
        raise HarnessError("Invalid STS2 public preview catalog") from error

    def get_image(item):
        path, remote = item
        webp = path.endswith(".webp")
        data = fetch_within_budget(remote, "image/webp" if webp else "image/png", _MAX_IMAGE, missing_ok=True)
        if data is not None and not (data[:4] == b"RIFF" and data[8:12] == b"WEBP" if webp
                                     else data.startswith(b"\x89PNG\r\n\x1a\n")):
            raise HarnessError("Invalid STS2 public preview image")
        return path, data

    result = {}
    total = 0
    items = iter(sorted(_paths(cards, enchantments).items()))
    with ThreadPoolExecutor(max_workers=_WORKERS) as workers:
        # map eagerly submits its inputs. Keep only one batch of image bodies
        # waiting to be included in the pack's size accounting.
        while batch := tuple(islice(items, _WORKERS)):
            for path, data in workers.map(get_image, batch):
                _remaining(deadline)
                if data is None:
                    continue
                total += len(data)
                if total > _MAX_PACK:
                    raise HarnessError("Spiresmith preview pack exceeds its size limit")
                result[path] = data
    if not any(path.startswith("portraits/") for path in result):
        raise HarnessError("No public Spiresmith portraits were available")
    return result
