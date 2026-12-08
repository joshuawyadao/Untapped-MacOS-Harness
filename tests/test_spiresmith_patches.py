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

    @unittest.skipUnless(shutil.which('node'), 'Node is required for quota timer execution')
    def test_deferred_quota_refresh_waits_for_a_reward_and_respects_retry(self):
        manager = '''class Manager {
  subscriptionRequest = null;
  isGameActive = false;
  subscriptionRefreshId = 0;
  state = {settings: {value: {steamUserId: "fixture"}}, spiresmithSubscription: {value: {tokens: null}}};
  activeReward = true;
  refreshTimer = null;
  failedRefreshRetry = null;
  loadGate = Promise.resolve();
  harnessRewardContext() { return this.activeReward; }
  canRefreshSubscription() { return true; }
  getPredictionContext() { return null; }
  refreshPredictions() {
    const context = this.getPredictionContext();
  }
  refreshSubscription() {
    if (!this.canRefreshSubscription() || !this.state.settings.value?.steamUserId) {
      return Promise.resolve();
    }
    if (this.subscriptionRequest) return this.subscriptionRequest;
    const refreshId = this.subscriptionRefreshId;
    this.clearRefreshTimer();
    this.subscriptionRequest = this.loadSubscription(refreshId).finally(() => {
      this.subscriptionRequest = null;
      this.scheduleSubscriptionRefresh();
    });
    return this.subscriptionRequest;
  }
  async loadSubscription(refreshId) {
    await this.loadGate;
    try {
      const data = await Services.Services.api.apis.sts2SpiresmithTokens.invoke({fixture: true});
      this.state.spiresmithSubscription.value.tokens = data;
      this.failedRefreshRetry = null;
    } catch (_) {
      this.failedRefreshRetry = {at: Date.now() + 1000};
    }
  }
  clearSubscription() {
    this.subscriptionRefreshId++;
    this.subscriptionRequest = null;
  }
  clearRefreshTimer() {
    clearTimeout(this.refreshTimer);
    this.refreshTimer = null;
  }
  scheduleSubscriptionRefresh() {
    this.clearRefreshTimer();
    if (!this.canRefreshSubscription() || this.subscriptionRequest) return;
    const next = this.state.spiresmithSubscription.value.tokens?.next;
    let refreshAt = next > Date.now() ? next : Infinity;
    if (this.failedRefreshRetry) {
      refreshAt = Math.min(refreshAt, this.failedRefreshRetry.at);
    }
    if (!Number.isFinite(refreshAt)) {
      return;
    }
    this.refreshTimer = setTimeout(() => {
      this.refreshTimer = null;
      void this.refreshSubscription();
    }, refreshAt - Date.now());
  }
}'''
        script = textwrap.dedent(r'''
            const assert = require("node:assert/strict");
            const fs = require("node:fs");
            const vm = require("node:vm");
            let now = 100;
            let timerId = 0;
            let lookups = 0;
            let fail = false;
            let responseGate = Promise.resolve();
            const timers = new Map();
            const invoke = async () => {
              lookups++;
              await responseGate;
              if (fail) throw new Error("synthetic failure");
              return {next: now + 100};
            };
            const context = {Date: {now: () => now},
              setTimeout: (fn, delay) => {timers.set(++timerId, {fn, due: now + delay}); return timerId;},
              clearTimeout: (id) => timers.delete(id),
              Services: {Services: {api: {apis: {sts2SpiresmithTokens: {invoke}}}}}};
            const manager = vm.runInNewContext(fs.readFileSync(0, "utf8") + "\nnew Manager()", context);
            const fire = (id) => {
              const {fn, due} = timers.get(id);
              timers.delete(id);
              now = due;
              fn();
            };
            (async () => {
              manager.refreshPredictions();
              await manager.subscriptionRequest;
              assert.equal(lookups, 1);
              const refillAt = timers.get(manager.refreshTimer).due;
              manager.activeReward = false;
              manager.scheduleSubscriptionRefresh();
              assert.equal(timers.get(manager.refreshTimer).due, refillAt);
              fire(manager.refreshTimer);
              assert.equal(lookups, 1);
              manager.activeReward = true;
              manager.refreshPredictions();
              manager.refreshPredictions();
              await manager.subscriptionRequest;
              assert.equal(lookups, 2);

              fail = true;
              await manager.refreshSubscription();
              assert.equal(lookups, 3);
              const retry = manager.refreshTimer;
              assert.equal(timers.get(retry).due, now + 1000);
              manager.refreshPredictions();
              await manager.refreshSubscription();
              assert.equal(manager.refreshTimer, retry);
              assert.equal(lookups, 3);
              fail = false;
              fire(retry);
              await manager.subscriptionRequest;
              assert.equal(lookups, 4);

              let finishLoad;
              manager.loadGate = new Promise((resolve) => {finishLoad = resolve;});
              const pending = manager.refreshSubscription();
              manager.activeReward = false;
              finishLoad();
              await pending;
              assert.equal(lookups, 4);
              manager.activeReward = true;
              manager.refreshPredictions();
              await manager.subscriptionRequest;
              assert.equal(lookups, 5);

              let finishResponse;
              responseGate = new Promise((resolve) => {finishResponse = resolve;});
              const inFlight = manager.refreshSubscription();
              await new Promise(setImmediate);
              assert.equal(lookups, 6);
              manager.activeReward = false;
              finishResponse();
              await inFlight;
              assert.equal(timers.get(manager.refreshTimer).due, now + 100);
              fire(manager.refreshTimer);
              assert.equal(lookups, 6);
              manager.activeReward = true;
              manager.refreshPredictions();
              await manager.subscriptionRequest;
              assert.equal(lookups, 7);
            })().catch((error) => {console.error(error); process.exitCode = 1;});
        ''')
        result = subprocess.run([shutil.which('node'), '-e', script],
                                input=port._replace(manager, port._QUOTA_REFRESH_PATCHES),
                                text=True, capture_output=True)
        self.assertEqual(result.returncode, 0, result.stderr)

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
