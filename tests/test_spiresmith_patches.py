"""Test the 3.13.1 request guard against changing synthetic game state."""

import shutil
import subprocess
import textwrap
import unittest

from harness import spiresmith_patches as port
from harness.asar import HarnessError


class SpiresmithPatchTests(unittest.TestCase):
    def test_rejects_missing_and_repeated_release_anchors(self):
        for source in ('other', 'anchor\nanchor'):
            with self.subTest(source=source), self.assertRaisesRegex(HarnessError, '3.13.1 patch anchor'):
                port._replace(source, [('anchor', 'new')])

    @unittest.skipUnless(shutil.which('node'), 'Node is required for request guard execution')
    def test_quota_and_exact_reward_requests_require_current_native_context(self):
        script = textwrap.dedent(r'''
            const assert = require("node:assert/strict");
            const vm = require("node:vm");
            const fs = require("node:fs");
            const guard = fs.readFileSync(0, "utf8");
            const steamId = "12345678901234567";
            const env = {
              UNTAPPED_HARNESS_SPIRESMITH: "1",
              UNTAPPED_HARNESS_MAIN_ACCOUNT: "1",
              UNTAPPED_HARNESS_CONTROLLED_ACCESS: "1",
              UNTAPPED_HARNESS_EXPECTED_STEAM_ID: steamId,
              UNTAPPED_HARNESS_EXPECTED_PROFILE: "0"
            };
            let enabled = true;
            let hasFeature = true;
            let gameRunning = true;
            let access = true;
            const global = { __untappedHarnessMainSteamVerified: true };
            const use = vm.runInNewContext(`class Manager { ${guard} }; new Manager()`, {
              process: {env}, global,
              GameMode: {Standard: "standard"},
              index: {Settings: {Instance: {get: () => enabled}}},
              isCombatInProgressFor: (room) => room?.combat === true,
              isRunInProgress: (game, context) => !game.isGameOver && context.health > 0,
              buildSpiresmithParams: (run) => ({request_payload: run}),
            });
            const context = {gameMode: "standard", isCustomGame: false, playerCount: 1, floor: 5, health: 40};
            use.state = {
              settings: {value: {steamUserId: steamId, currentProfile: 0}},
              nGame: {value: {room: {combat: false}}},
              itemLayout: {value: {source: "cardReward"}},
              activeCardChoices: {value: {source: "cardReward", cards: ["CARD.FIXTURE"]}},
            };
            use.getPredictionContext = () => context;
            use.isGameRunning = () => gameRunning;
            use.hasSpiresmithFeature = () => hasFeature;
            use.canRequestPredictions = () => access;
            use.updateRunActivation = () => "active";
            use.getCardRewardParams = (run) => ({floor: run.floor, cards: use.state.activeCardChoices.value.cards});
            const classify = (request) => use.harnessAuthorizeSpiresmith(request);
            const quota = {
              url: `https://api.sts2.untapped.gg/api/v1/spiresmith/tokens?steam_id=${steamId}&profile_id=0&party_size=1`,
              method: "GET", body: null
            };
            const reward = {
              url: "https://api.sts2.untapped.gg/api/v1/global-stats/sagemaker-card-reward/",
              method: "POST", body: JSON.stringify({request_payload: {floor: 5, cards: ["CARD.FIXTURE"]}})
            };
            assert.equal(classify(quota), true);
            assert.equal(classify(reward), true);
            function denyBoth() {
              assert.equal(classify(quota), false);
              assert.equal(classify(reward), false);
            }
            for (const marker of ["UNTAPPED_HARNESS_SPIRESMITH", "UNTAPPED_HARNESS_MAIN_ACCOUNT", "UNTAPPED_HARNESS_CONTROLLED_ACCESS"]) {
              delete env[marker];
              denyBoth();
              env[marker] = "1";
            }
            global.__untappedHarnessMainSteamVerified = false; denyBoth(); global.__untappedHarnessMainSteamVerified = true;
            hasFeature = false; denyBoth(); hasFeature = true;
            enabled = false; denyBoth(); enabled = true;
            gameRunning = false; denyBoth(); gameRunning = true;
            use.state.settings.value.currentProfile = 2; denyBoth(); use.state.settings.value.currentProfile = 0;
            use.state.settings.value.steamUserId = "23456789012345678"; denyBoth(); use.state.settings.value.steamUserId = steamId;
            context.gameMode = "daily"; denyBoth(); context.gameMode = "standard";
            context.isCustomGame = true; denyBoth(); context.isCustomGame = false;
            context.playerCount = 2; denyBoth(); context.playerCount = 1;
            use.state.itemLayout.value.source = "merchant"; denyBoth(); use.state.itemLayout.value.source = "cardReward";
            use.state.activeCardChoices.value.source = "bundle"; denyBoth(); use.state.activeCardChoices.value.source = "cardReward";
            use.state.nGame.value.isInspectCardScreenOpen = true; denyBoth(); use.state.nGame.value.isInspectCardScreenOpen = false;
            use.state.nGame.value.room.combat = true; denyBoth(); use.state.nGame.value.room.combat = false;
            assert.equal(classify({...quota, url: quota.url.replace("party_size=1", "party_size=2")}), false);
            assert.equal(classify({...reward, url: reward.url.replace("card-reward", "future-cards")}), false);
            assert.equal(classify({...reward, url: reward.url.replace("card-reward", "card-reward-debug")}), false);
            access = false; assert.equal(classify(reward), false); access = true;
            use.state.activeCardChoices.value.cards = ["CARD.NEXT"];
            assert.equal(classify(reward), false);
            assert.equal(classify({...reward, body: JSON.stringify({request_payload: {floor: 5, cards: ["CARD.NEXT"]}})}), true);
        ''')
        result = subprocess.run([shutil.which('node'), '-e', script], input=port._REWARD_GUARD,
                                text=True, capture_output=True)
        self.assertEqual(result.returncode, 0, result.stderr)
