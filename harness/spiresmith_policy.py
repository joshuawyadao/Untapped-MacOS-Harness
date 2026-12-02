"""Limit the pinned Spiresmith wire format to bound solo reward requests."""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from urllib.parse import parse_qsl

from . import gateway
from .gateway import Denied

_API = "https://api.sts2.untapped.gg"
_REWARD_URL = _API + "/api/v1/global-stats/sagemaker-card-reward/"
_TOKENS_URL = _API + "/api/v1/spiresmith/tokens"
_REQUEST_FIELDS = {"url", "method", "headers", "body"}
_REWARD_FIELDS = {"seed", "floor", "steam_id", "profile_id", "party_size",
                  "game_version", "request_payload"}
_RUN_FIELDS = {"steam_branch", "room_type", "has_been_rerolled", "offered_cards", "deck",
               "relics", "potions", "gold", "health", "max_health", "floor_within_act", "act",
               "character"}
_BOSS_FIELDS = {"act_boss", "act_second_boss"}
_ROOM_TYPES = {"monster", "elite", "boss", "treasure", "shop", "event", "rest_site", "map"}
_CHARACTERS = {"CHARACTER.IRONCLAD", "CHARACTER.SILENT", "CHARACTER.REGENT",
               "CHARACTER.NECROBINDER", "CHARACTER.DEFECT", "CHARACTER.FOOL"}
_STEAM_ID = re.compile(r"[1-9][0-9]{0,19}")
_BEARER = re.compile(r"Bearer [A-Za-z0-9._~+/-]+={0,2}")
_SEED = re.compile(r"[A-Z0-9]{1,32}")
_MODEL_ID = re.compile(r"[A-Z][A-Z_]*\.[A-Z0-9_]{1,80}")


def _matches(pattern, value):
    return isinstance(value, str) and pattern.fullmatch(value) is not None


def _model_id(value, category):
    return _matches(_MODEL_ID, value) and value.startswith(category + ".")


def _integer(value, minimum=0, maximum=2**31 - 1):
    return type(value) is int and minimum <= value <= maximum


def _array(value, maximum, validate, minimum=0):
    return isinstance(value, list) and minimum <= len(value) <= maximum and all(map(validate, value))


def _object(value, required, optional=frozenset()):
    return isinstance(value, dict) and required <= value.keys() <= required | optional


def _card(value, *, offered=False):
    optional = {"enchantment", "modifying_relics"} if offered else {"enchantment"}
    return (_object(value, {"id", "upgrades"}, optional)
            and _model_id(value["id"], "CARD") and _integer(value["upgrades"])
            and ("enchantment" not in value or _model_id(value["enchantment"], "ENCHANTMENT"))
            and ("modifying_relics" not in value or _array(
                value["modifying_relics"], 16, lambda item: _model_id(item, "RELIC"))))


def _relic(value):
    if not isinstance(value, dict) or not _model_id(value.get("id"), "RELIC"):
        return False
    fields = {
        "RELIC.PAELS_TOOTH": ("serializable_cards", lambda items: _array(items, 64, _card)),
        "RELIC.SILVER_CRUCIBLE": ("times_used", _integer),
        "RELIC.LIZARD_TAIL": ("was_used", lambda value: type(value) is bool),
    }
    required = {"id"}
    if value["id"] in fields:
        name, validate = fields[value["id"]]
        if name not in value or not validate(value[name]):
            return False
        required.add(name)
    return (_object(value, required, {"is_melted"})
            and ("is_melted" not in value or type(value["is_melted"]) is bool))


def _run(value):
    if not _object(value, _RUN_FIELDS, _BOSS_FIELDS):
        return False
    return (value["steam_branch"] == "public"
            and isinstance(value["room_type"], str) and value["room_type"] in _ROOM_TYPES
            and type(value["has_been_rerolled"]) is bool
            and _array(value["offered_cards"], 32, lambda item: _card(item, offered=True), minimum=1)
            and _array(value["deck"], 512, _card)
            and _array(value["relics"], 256, _relic)
            and _array(value["potions"], 16, lambda item: _model_id(item, "POTION"))
            and _integer(value["gold"]) and _integer(value["health"], minimum=1)
            and _integer(value["max_health"], minimum=value["health"])
            and _integer(value["floor_within_act"], minimum=1)
            and _model_id(value["act"], "ACT")
            and all(_model_id(value[key], "ENCOUNTER") for key in _BOSS_FIELDS & value.keys())
            and isinstance(value["character"], str) and value["character"] in _CHARACTERS)


def _headers(supplied, *, has_body):
    if not isinstance(supplied, dict):
        raise Denied()
    headers = {}
    for name, value in supplied.items():
        if not isinstance(name, str) or not name.isascii() or not gateway._text_safe(value):
            raise Denied()
        key = name.lower()
        if key in headers or key not in ("authorization", "accept", "content-type"):
            raise Denied()
        if key != "authorization" and value.lower() != "application/json":
            raise Denied()
        headers[key] = value
    auth = headers.get("authorization", "")
    if len(auth) > 8199 or not _matches(_BEARER, auth) or (has_body and "content-type" not in headers):
        raise Denied()
    return headers


class RewardPolicy:
    """Extend the existing gateway for one verified main-account game session."""

    def __init__(self, expected_steam_id: str, expected_profile: int, game_version: str,
                 game_active: Callable[[], bool]):
        if (not _matches(_STEAM_ID, expected_steam_id) or not _integer(expected_profile, maximum=99)
                or not _matches(gateway._VERSION, game_version) or not callable(game_active)):
            raise ValueError("Invalid Spiresmith session binding")
        self._steam_id = expected_steam_id
        self._profile = expected_profile
        self._game_version = game_version
        self._game_active = game_active

    def _tokens(self, url, method, body):
        if method != "GET" or body is not None or not gateway._text_safe(url) or "#" in url:
            raise Denied()
        query = url[len(_TOKENS_URL) + 1:]
        if len(query) > 128 or "%" in query:
            raise Denied()
        try:
            fields = gateway._unique_object(parse_qsl(query, keep_blank_values=True,
                                                       strict_parsing=True, max_num_fields=3))
        except ValueError:
            raise Denied() from None
        if fields != {"steam_id": self._steam_id, "profile_id": str(self._profile), "party_size": "1"}:
            raise Denied()

    def _reward(self, method, body):
        if method != "POST" or not isinstance(body, str):
            raise Denied()
        try:
            raw = body.encode("utf-8")
            if len(raw) > gateway.MAX_REQUEST:
                raise Denied()
            value = json.loads(body, object_pairs_hook=gateway._unique_object,
                               parse_constant=gateway._reject_json_constant)
        except (ValueError, RecursionError):
            raise Denied() from None
        # The pinned companion checks the standard-mode reward source before building this
        # request. The wire format carries the solo party size but neither of those fields.
        if (not _object(value, _REWARD_FIELDS) or not _matches(_SEED, value["seed"])
                or not _integer(value["floor"], minimum=1) or value["steam_id"] != self._steam_id
                or not _integer(value["profile_id"], self._profile, self._profile)
                or not _integer(value["party_size"], 1, 1) or value["game_version"] != self._game_version
                or not _run(value["request_payload"])):
            raise Denied()
        return raw

    def validate(self, payload):
        url = payload.get("url") if isinstance(payload, dict) else None
        reward = url == _REWARD_URL
        tokens = isinstance(url, str) and url.startswith(_TOKENS_URL + "?")
        if not reward and not tokens:
            return gateway._validate(payload)
        if set(payload) != _REQUEST_FIELDS:
            raise Denied()
        headers = _headers(payload["headers"], has_body=reward)
        if reward:
            route, raw = "spiresmith_reward", self._reward(payload["method"], payload["body"])
        else:
            self._tokens(url, payload["method"], payload["body"])
            route, raw = "spiresmith_tokens", None
        try:
            game_active = self._game_active()
        except Exception:
            raise Denied() from None
        if game_active is not True:
            raise Denied()
        return route, url, headers, raw
