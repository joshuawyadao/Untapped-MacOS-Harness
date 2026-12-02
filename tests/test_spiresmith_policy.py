"""Synthetic tests for the reviewed 3.13.1 Spiresmith request envelope."""

import json
import unittest
from unittest.mock import Mock

from harness import gateway
from harness.spiresmith_policy import RewardPolicy


API = "https://api.sts2.untapped.gg"
REWARD = API + "/api/v1/global-stats/sagemaker-card-reward/"
TOKENS = API + "/api/v1/spiresmith/tokens"
STEAM_ID = "12345678901234567"
PROFILE = 2
VERSION = "v0.111.1"
QUERY = f"steam_id={STEAM_ID}&profile_id={PROFILE}&party_size=1"
HEADERS = {"Accept": "application/json", "Content-Type": "application/json",
           "Authorization": "Bearer synthetic-token.example"}


def reward_body():
    return {
        "seed": "DQ81VQY79V", "floor": 27, "steam_id": STEAM_ID,
        "profile_id": PROFILE, "party_size": 1, "game_version": VERSION,
        "request_payload": {
            "steam_branch": "public", "room_type": "elite", "has_been_rerolled": False,
            "offered_cards": [{"id": "CARD.POMMEL_STRIKE", "upgrades": 1,
                               "modifying_relics": ["RELIC.WAR_PAINT"]},
                              {"id": "CARD.SHRUG_IT_OFF", "upgrades": 0}],
            "deck": [{"id": "CARD.BASH", "upgrades": 1, "enchantment": "ENCHANTMENT.SHARP"},
                     {"id": "CARD.STRIKE_IRONCLAD", "upgrades": 0}],
            "relics": [
                {"id": "RELIC.BURNING_BLOOD"},
                {"id": "RELIC.PAELS_TOOTH", "is_melted": False,
                 "serializable_cards": [{"id": "CARD.BASH", "upgrades": 0}]},
                {"id": "RELIC.SILVER_CRUCIBLE", "times_used": 1},
                {"id": "RELIC.LIZARD_TAIL", "was_used": False},
            ],
            "potions": ["POTION.FIRE_POTION"], "gold": 54, "health": 31, "max_health": 80,
            "floor_within_act": 12, "act": "ACT.UNDREDGE", "act_boss": "ENCOUNTER.VANTOM",
            "act_second_boss": "ENCOUNTER.THE_KIN", "character": "CHARACTER.IRONCLAD",
        },
    }


def envelope(url=REWARD, method="POST", *, body=None, headers=None):
    if headers is None:
        headers = HEADERS.copy()
    if body is None and method == "POST":
        body = json.dumps(reward_body())
    return {"url": url, "method": method, "headers": headers, "body": body}


class RewardPolicyTests(unittest.TestCase):
    def setUp(self):
        self.active = Mock(return_value=True)
        self.policy = RewardPolicy(STEAM_ID, PROFILE, VERSION, self.active)

    def test_reward_and_token_requests_accept_the_reviewed_wire_shape(self):
        reward = envelope()
        expected_headers = {name.lower(): value for name, value in HEADERS.items()}
        self.assertEqual(self.policy.validate(reward),
                         ("spiresmith_reward", REWARD, expected_headers, reward["body"].encode()))
        tokens = TOKENS + "?" + QUERY
        self.assertEqual(self.policy.validate(envelope(tokens, "GET")),
                         ("spiresmith_tokens", tokens, expected_headers, None))
        self.assertEqual(self.active.call_count, 2)

    def test_optional_fields_can_be_omitted_by_json_stringify(self):
        data = reward_body()
        run = data["request_payload"]
        del run["act_boss"], run["act_second_boss"], run["offered_cards"][0]["modifying_relics"]
        del run["deck"][0]["enchantment"], run["relics"][1]["is_melted"]
        self.assertEqual(self.policy.validate(envelope(body=json.dumps(data)))[0], "spiresmith_reward")

    def test_only_exact_urls_methods_and_token_query_are_accepted(self):
        for request in (
            envelope(REWARD, "GET"), envelope(REWARD[:-1]), envelope(REWARD + "?"),
            envelope(REWARD + "#"), envelope(REWARD.replace("https:", "http:")),
            envelope(REWARD.replace(".gg/", ".gg:443/")),
            envelope(REWARD.replace(".gg/", ".gg.example/")),
            envelope(REWARD.replace("https://", "https://user@")),
            envelope(TOKENS + "?" + QUERY), envelope(TOKENS, "GET"),
            envelope(TOKENS + "?" + QUERY, "GET", body="{}"),
            envelope(TOKENS + "?" + QUERY + "&party_size=1", "GET"),
            envelope(TOKENS + "?" + QUERY + "&game_version=v0.111.1", "GET"),
            envelope(TOKENS + "?" + QUERY.replace("steam_id", "%73team_id"), "GET"),
            envelope(TOKENS + "?" + QUERY.replace("party_size=1", "party_size=2"), "GET"),
            envelope(TOKENS + "?" + QUERY.replace("profile_id=2", "profile_id=02"), "GET"),
            envelope(TOKENS + "?" + QUERY.replace(STEAM_ID, "123"), "GET"),
        ):
            with self.subTest(url=request["url"], method=request["method"]):
                with self.assertRaises(gateway.Denied):
                    self.policy.validate(request)
        self.active.assert_not_called()

    def test_reward_mutations_at_each_level_are_denied(self):
        mutations = (
            (("steam_id",), "01234567890123456"), (("steam_id",), int(STEAM_ID)),
            (("profile_id",), 3), (("profile_id",), 2.0), (("party_size",), True),
            (("party_size",), 2), (("game_version",), "0.111.1"),
            (("seed",), "private seed text"), (("floor",), -1),
            (("request_payload", "steam_branch"), "public-beta"),
            (("request_payload", "room_type"), ["elite"]),
            (("request_payload", "has_been_rerolled"), 0),
            (("request_payload", "character"), "CHARACTER.MODDED"),
            (("request_payload", "health"), 81),
            (("request_payload", "offered_cards"), []),
            (("request_payload", "offered_cards", 0, "modifying_relics"), ["CARD.BASH"]),
            (("request_payload", "offered_cards", 0, "coordinates"), [50, 76]),
            (("request_payload", "deck", 0, "upgrades"), True),
            (("request_payload", "relics", 0, "serializable_cards"), []),
            (("request_payload", "relics", 1, "serializable_cards", 0, "private"), 1),
            (("request_payload", "relics", 2, "times_used"), "1"),
            (("request_payload", "relics", 3, "was_used"), 0),
            (("request_payload", "potions"), [{"id": "POTION.FIRE_POTION"}]),
            (("request_payload", "save_path"), "private"),
            (("upload_token",), "synthetic"),
        )
        for path, replacement in mutations:
            with self.subTest(path=path):
                value = reward_body()
                target = value
                for key in path[:-1]:
                    target = target[key]
                target[path[-1]] = replacement
                with self.assertRaises(gateway.Denied):
                    self.policy.validate(envelope(body=json.dumps(value)))
        self.active.assert_not_called()

    def test_duplicate_nonstandard_and_unbounded_json_is_denied(self):
        good = json.dumps(reward_body())
        for bad in (good.replace('"party_size": 1', '"party_size": 1, "party_size": 1'),
                    good.replace('"upgrades": 1', '"upgrades": 1, "upgrades": 1', 1),
                    good.replace('"health": 31', '"health": NaN'),
                    good + " " * gateway.MAX_REQUEST,
                    good.replace('"gold": 54', '"gold": ' + "[" * 2_000 + "]" * 2_000),
                    good[:8] + "\ud800" + good[8:]):
            with self.subTest(case=bad[:40]):
                with self.assertRaises(gateway.Denied):
                    self.policy.validate(envelope(body=bad))
        self.active.assert_not_called()

    def test_bearer_and_json_headers_only(self):
        for headers in ({}, {**HEADERS, "Cookie": "synthetic=1"},
                        {**HEADERS, "authorization": HEADERS["Authorization"]},
                        {**HEADERS, "Authorization": "Basic synthetic"},
                        {**HEADERS, "Authorization": "Bearer bad\r\nheader"},
                        {**HEADERS, "Content-Type": "text/plain"},
                        {**HEADERS, "Accept": ["application/json"]},
                        {"Authorization": "Bearer token"}):
            with self.subTest(names=tuple(headers)):
                with self.assertRaises(gateway.Denied):
                    self.policy.validate(envelope(headers=headers))
        self.active.assert_not_called()

    def test_unavailable_target_denies_new_routes_and_preserves_default_policy(self):
        public = envelope("https://sts2json.untapped.gg/data/public/latest/eng/cards.json", "GET")
        for active in (False, None, "true", OSError("private process detail")):
            self.active.reset_mock(side_effect=True)
            self.active.side_effect = active if isinstance(active, Exception) else None
            self.active.return_value = active
            for request in (envelope(), envelope(TOKENS + "?" + QUERY, "GET")):
                with self.assertRaises(gateway.Denied) as failure:
                    self.policy.validate(request)
                self.assertEqual(str(failure.exception), "")
            self.assertEqual(self.policy.validate(public), gateway._validate(public))
            self.assertEqual(self.active.call_count, 2)

    def test_existing_gateway_still_blocks_new_routes_and_all_upload_variants(self):
        for request in (envelope(), envelope(TOKENS + "?" + QUERY, "GET")):
            with self.assertRaises(gateway.Denied):
                gateway._validate(request)
        for url, method in (
            (API + "/api/v1/global-stats/sagemaker-future-cards/", "POST"),
            (API + "/api/v1/global-stats/sagemaker-debug/", "POST"),
            (API + "/api/v1/global-stats/card-reward-stats/", "POST"),
            (API + "/api/v1/global-stats/card-reward-stats-debug/", "POST"),
            (API + "/api/v1/upload-tokens", "GET"),
            (API + "/api/v1/upload-tokens", "POST"),
            (API + "/api/v1/runs/upload/", "POST"),
            (API + f"/api/v1/runs/history/{STEAM_ID}/", "GET"),
            ("https://adw5ms8gif.execute-api.us-west-2.amazonaws.com/live", "POST"),
            ("https://error-report.companion.untapped.gg", "POST"),
            ("https://synthetic.s3.amazonaws.com/run.json", "PUT"),
        ):
            with self.subTest(url=url, method=method):
                with self.assertRaises(gateway.Denied):
                    self.policy.validate(envelope(url, method))
        self.active.assert_not_called()
