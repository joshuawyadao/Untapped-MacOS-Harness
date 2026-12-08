"""Exercise the pilot's real loopback boundary with a synthetic upstream."""

import http.client
import json
import unittest
from urllib.parse import urlsplit

from harness.gateway import Gateway
from harness.spiresmith_policy import RewardPolicy
from tests.test_spiresmith_policy import (API, PROFILE, QUERY, REWARD, STEAM_ID, TOKENS,
                                         VERSION, envelope, reward_body)


def send(gateway, payload):
    port = urlsplit(gateway.url).port
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    try:
        connection.request("POST", "/fetch", json.dumps(payload), {
            "X-Harness-Key": gateway.key, "Content-Type": "application/json",
        })
        response = connection.getresponse()
        return response.status, response.read()
    finally:
        connection.close()


class SpiresmithGatewayTests(unittest.TestCase):
    def test_only_bound_live_reward_and_tokens_reach_transport(self):
        score = {"offered_cards": {"CARD.POMMEL_STRIKE": {
            "pred_pick_pct_other_offers_masked": 73}}, "skip_button": {
            "pred_pick_pct_other_offers_masked": 9}}
        quota = {"tokens": {"available": 1}}
        sent = []
        active = True

        def synthetic_transport(method, url, _headers, body):
            sent.append((method, url, json.loads(body) if body else None))
            return 200, {"Content-Type": "application/json"}, json.dumps(
                score if url == REWARD else quota).encode()

        reward, tokens = envelope(), envelope(TOKENS + "?" + QUERY, "GET")
        with Gateway(transport=synthetic_transport) as legacy:
            self.assertEqual([send(legacy, request)[0] for request in (reward, tokens)], [403, 403])
        policy = RewardPolicy(STEAM_ID, PROFILE, VERSION, lambda: active)
        with Gateway(transport=synthetic_transport, reward_policy=policy) as pilot:
            for payload, expected in ((reward, score), (tokens, quota)):
                status, body = send(pilot, payload)
                self.assertEqual((status, json.loads(body)), (200, expected))
            history = {**reward_body(), "run_history": ["synthetic save"]}
            for denied in (envelope(body=json.dumps(history)),
                           envelope(TOKENS + "?" + QUERY.replace("profile_id=2", "profile_id=1"), "GET"),
                           envelope(REWARD.replace("card-reward", "future-cards")),
                           envelope(REWARD.replace("card-reward", "card-reward-debug")),
                           envelope(API + "/api/v1/upload-token/"),
                           envelope("https://example.invalid/upload/run.json")):
                self.assertEqual(send(pilot, denied)[0], 403)
            active = False
            self.assertEqual([send(pilot, request)[0] for request in (reward, tokens)], [403, 403])
            self.assertEqual(pilot.counts, {("spiresmith_reward", 200): 1,
                                            ("spiresmith_tokens", 200): 1, ("denied", 403): 8})
        self.assertEqual(sent, [("POST", REWARD, reward_body()),
                                ("GET", TOKENS + "?" + QUERY, None)])
