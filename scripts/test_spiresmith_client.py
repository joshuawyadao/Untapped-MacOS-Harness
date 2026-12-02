"""Exercise the pinned Spiresmith client against an offline loopback gateway."""

import argparse
import json
import shutil
import subprocess
from pathlib import Path

from harness import gateway, spiresmith_network, spiresmith_patches, spiresmith_trial
from harness.asar import Archive, HarnessError, sha256
from harness.spiresmith_policy import RewardPolicy


STEAM_ID = "12345678901234567"
PROFILE = 0
VERSION = "v0.111.1"
SEED = "FIXTURE123"
TOKEN = "synthetic-smoke-token"
API = "https://api.sts2.untapped.gg"
TOKENS = API + f"/api/v1/spiresmith/tokens?steam_id={STEAM_ID}&profile_id={PROFILE}&party_size=1"
REWARD = API + "/api/v1/global-stats/sagemaker-card-reward/"


def _between(source, first, last):
    if source.count(first) != 1 or source.count(last) != 1:
        raise HarnessError("Offline smoke check could not identify the pinned client segment")
    start, end = source.index(first), source.index(last)
    if end <= start:
        raise HarnessError("Unexpected pinned client segment order")
    return source[start:end]


def _scripts(args):
    port = spiresmith_patches
    if args.source_asar:
        data = args.source_asar.read_bytes()
        if sha256(data) != port.ASAR_SHA256:
            raise HarnessError("Unrecognized source ASAR")
        entries = port.patched_entries(Archive(data))
        core, services = entries[port.CORE], entries[port.SERVICES]
    else:
        session = spiresmith_trial.verify_candidate(args.session)
        archive = Archive((session / "Companion.app/Contents/Resources/app.asar").read_bytes())
        core, services = archive.read(port.CORE), archive.read(port.SERVICES)
    core, services = core.decode(), services.decode()
    return {
        "adapter": spiresmith_network.adapter().decode(),
        "core": "\n".join((
            _between(core, "var GameMode =", "const PREFERRED_AUTHOR_OVERRIDE ="),
            _between(core, "class StatsQuery {", "class Sts2StatsManager {"),
            _between(core, "class SpiresmithManager {", "function getSpiresmithBaselinePredictions("),
        )),
        "services": "\n".join((
            _between(services, "function harnessIsPrivateSpiresmithRequest(", "async function refreshAccessToken("),
            _between(services, "class CachedFetch {", "const BASE_API_URL ="),
            _between(services, "function createSts2UntappedApi() {", "function createYgomUntappedApi() {"),
        )),
    }


_NODE = r'''
const assert = require("node:assert/strict");
const {EventEmitter} = require("node:events");
const fs = require("node:fs");
const vm = require("node:vm");
const fixture = JSON.parse(fs.readFileSync(0, "utf8"));
const writes = [];
const log = Object.fromEntries(["debug", "info", "warn", "error", "verbose"].map(
  (level) => [level, (...value) => writes.push(value)]
));
const env = {
  UNTAPPED_HARNESS_SPIRESMITH: "1", UNTAPPED_HARNESS_MAIN_ACCOUNT: "1",
  UNTAPPED_HARNESS_CONTROLLED_ACCESS: "1", UNTAPPED_HARNESS_EXPECTED_STEAM_ID: fixture.steamId,
  UNTAPPED_HARNESS_EXPECTED_PROFILE: String(fixture.profile),
};
const global = {__untappedHarnessMainSteamVerified: true};
const ctx = vm.createContext({global, process: {env}, URL, Buffer, log, setTimeout, clearTimeout});
ctx.require = (name) => {
  assert.equal(name, "node:url");
  return {URL, URLSearchParams};
};
const localFetch = async (url, init) => {
  assert.equal(url, fixture.gateway);
  const response = await fetch(url, {method: init.method, headers: init.headers, body: init.body});
  response.buffer = async () => Buffer.from(await response.arrayBuffer());
  return response;
};
localFetch.Response = Response;
ctx.module = {exports: {}};
vm.runInContext(fixture.adapter, ctx);
const adapter = ctx.module.exports.install({
  electron: {shell: {openExternal: () => { throw new Error("Unexpected browser handoff"); }}},
  gatewayUrl: fixture.gateway, gatewayKey: fixture.gatewayKey, originalLoad: () => localFetch, event: () => {},
});
ctx.fetch$1 = adapter.loadFetch();

class State {
  constructor(_name, initial) { this.initial = initial; this.value = initial(); }
  set(value) { this.value = value; }
  clear() { this.value = this.initial(); }
  update(patch) { this.value = {...this.value, ...patch}; }
}
const account = new EventEmitter();
let feature = true;
account.hasFeature = (name) => feature && name === "uc.sts2-spiresmith";
account.load = () => [];
account.getAccount = () => ({});
account.getFranchiseAccountDetails = () => ({entitlements: []});
const vendorSettings = new Map([["sts2.enableSpiresmith", true]]);
ctx.index = {ONE_SECOND: 1000, ONE_MINUTE: 60000, ONE_DAY: 86400000, deepEqual: (a,b) => JSON.stringify(a) === JSON.stringify(b),
  Settings: {Instance: {get: (key) => vendorSettings.get(key), set: (key, value) => vendorSettings.set(key, value)}}};
ctx.Entitlement = {Sts2SpiresmithUnlimited: "unlimited", Sts2SpiresmithLite: "lite"};
ctx.Services = {account, authentication: {}, IpcState: State, isAvailable: (data) => !!data?.value};
ctx.Services.Services = ctx.Services;
const client = vm.runInContext(fixture.services + "\n({createSts2UntappedApi, fetchWithAccessToken})", ctx);
ctx.Services.authentication.fetchAuthenticatedApiWithInit = async (franchise, path, init) => {
  assert.equal(franchise, "STS2");
  return client.fetchWithAccessToken(fixture.api + path, {
    ...init, headers: {Accept: "application/json", "Content-Type": "application/json", ...init.headers},
  }, {oauthTokens: {accessToken: fixture.token}});
};
ctx.Services.api = {apis: client.createSts2UntappedApi()};
const {Manager, standard, elite} = vm.runInContext(fixture.core + "\n({Manager: SpiresmithManager, standard: GameMode.Standard, elite: RoomType.Elite})", ctx);
const state = {
  settings: {value: {steamUserId: fixture.steamId, currentProfile: fixture.profile, version: fixture.version}},
  steamBranch: {value: "public"},
  runContext: {value: {runStartTime: 1, seed: fixture.seed, floor: 14, floorWithinAct: 3, currentRoomType: elite,
    gameMode: standard, isCustomGame: false, playerCount: 1, characterId: "IRONCLAD", health: 31, maxHealth: 80,
    actId: "ACT.UNDREDGE", actBossId: "ENCOUNTER.VANTOM", gold: 54,
    deck: [{id: "CARD.BASH", upgrades: 0}], potions: ["POTION.FIRE_POTION"],
    relics: [{id: "RELIC.BURNING_BLOOD"}, {id: "RELIC.LIZARD_TAIL", wasUsed: false}]}},
  activeCardChoices: {value: {source: "cardReward", cards: [
    {id: "POMMEL_STRIKE", upgradeLevel: 1, modifyingRelics: ["RELIC.WAR_PAINT"]}, {id: "SHRUG_IT_OFF", upgradeLevel: 0},
  ]}},
  nGame: {value: {scene: "MegaCrit.Sts2.NRun", room: {type: "combat", isCombatInProgress: false}}},
  itemLayout: {value: {source: "cardReward"}},
  nnDebug: new State("", () => null), spiresmithChoicePredictions: new State("", () => null),
  spiresmithFutureCards: new State("", () => null), spiresmithPendingActivationRun: new State("", () => null),
  spiresmithSubscription: new State("", () => ({plan:null, tokens:null, refreshStatus:"idle", updatedAt:null})),
};
const manager = new Manager(state, {recordReward: () => { throw new Error("Unexpected reward history write"); }}, () => true);
async function denied(url, method, body) {
  const response = await localFetch(fixture.gateway, {method: "POST", headers: {
    "Content-Type": "application/json", "X-Harness-Key": fixture.gatewayKey,
  }, body: JSON.stringify({url, method, body, headers: {
    "Content-Type": "application/json", "Authorization": "Bearer " + fixture.token,
  }})});
  assert.equal(response.status, 403);
  await response.arrayBuffer();
}
(async () => {
  delete env.UNTAPPED_HARNESS_SPIRESMITH;
  manager.refreshPredictions();
  assert.equal(manager.subscriptionRequest, null);
  env.UNTAPPED_HARNESS_SPIRESMITH = "1";
  feature = false;
  manager.refreshPredictions();
  assert.equal(manager.subscriptionRequest, null);
  feature = true;
  manager.refreshPredictions();
  assert.notEqual(manager.subscriptionRequest, null);
  await manager.subscriptionRequest;
  assert.equal(state.spiresmithSubscription.value.tokens?.remainingUses, 2);
  manager.refreshPredictions();
  assert.notEqual(manager.choicePredictions.current, null);
  await manager.choicePredictions.current;
  assert.equal(state.spiresmithChoicePredictions.value.value.offered_cards["CARD.POMMEL_STRIKE"].pred_pick_pct_other_offers_masked, 0.72);
  assert.equal(state.spiresmithChoicePredictions.value.value.offered_cards["CARD.SHRUG_IT_OFF"].pred_pick_pct_other_offers_masked, 0.17);
  assert.equal(state.spiresmithChoicePredictions.value.value.skip_button.pred_pick_pct_other_offers_masked, 0.11);
  assert.equal(state.spiresmithFutureCards.value, null);
  state.itemLayout.value.source = "merchant";
  manager.refreshPredictions();
  assert.equal(state.spiresmithChoicePredictions.value, null);
  await assert.rejects(ctx.fetch$1(fixture.tokens, {method: "GET"}), /active reward/);
  await denied(fixture.api + "/api/v1/runs/upload/", "POST", "{}");
  await denied(fixture.api + "/api/v1/global-stats/sagemaker-future-cards/", "POST", "{}");
  await denied(fixture.reward, "POST", JSON.stringify({seed: fixture.seed}));
  assert.equal(ctx.Services.api.apis.sts2SpiresmithChoicePredictions.getDebugEntries("sts2SpiresmithChoicePredictions").length, 0);
  assert.equal(ctx.Services.api.apis.sts2SpiresmithTokens.getDebugEntries("sts2SpiresmithTokens").length, 0);
  assert.ok([fixture.seed, fixture.steamId, fixture.token].every((value) => !JSON.stringify(writes).includes(value)));
})().finally(() => manager.dispose()).catch(() => {
  console.error("Synthetic client assertions failed");
  process.exitCode = 1;
});
'''


def _response(value):
    return 200, {"content-type": "application/json"}, json.dumps(value).encode()


def smoke(scripts, node):
    calls = []

    def transport(method, url, headers, body):
        calls.append((method, url, headers, body))
        if url == TOKENS:
            return _response({"current_tokens": 2, "last_seed": SEED, "last_floor": 4})
        if url == REWARD:
            return _response({"offered_cards": {
                "CARD.POMMEL_STRIKE": {"pred_pick_pct_other_offers_masked": 0.72},
                "CARD.SHRUG_IT_OFF": {"pred_pick_pct_other_offers_masked": 0.17},
            }, "skip_button": {"pred_pick_pct_other_offers_masked": 0.11}})
        raise HarnessError("Unexpected synthetic upstream route")

    policy = RewardPolicy(STEAM_ID, PROFILE, VERSION, lambda: True)
    with gateway.Gateway(transport=transport, reward_policy=policy) as local:
        payload = {**scripts, "gateway": local.url, "gatewayKey": local.key, "steamId": STEAM_ID,
                   "profile": PROFILE, "version": VERSION, "seed": SEED, "token": TOKEN,
                   "tokens": TOKENS, "reward": REWARD, "api": API}
        result = subprocess.run([node, "-e", _NODE], input=json.dumps(payload), text=True,
                                capture_output=True, timeout=15, check=False, env={})
        if result.returncode:
            raise HarnessError("Synthetic client assertions failed")
        if local.counts != {("spiresmith_tokens", 200): 1, ("spiresmith_reward", 200): 1, ("denied", 403): 3}:
            raise HarnessError("Unexpected gateway outcome")

    if [(method, url) for method, url, _, _ in calls] != [("GET", TOKENS), ("POST", REWARD)]:
        raise HarnessError("Unexpected synthetic upstream requests")
    wire = json.loads(calls[1][3])
    if (calls[0][3] is not None or wire["request_payload"]["offered_cards"] != [
        {"id": "CARD.POMMEL_STRIKE", "upgrades": 1, "modifying_relics": ["RELIC.WAR_PAINT"]},
        {"id": "CARD.SHRUG_IT_OFF", "upgrades": 0},
    ]):
        raise HarnessError("Unexpected pinned client quota or score request body")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--source-asar", type=Path, help="Unmodified pinned 3.13.1 vendor ASAR")
    group.add_argument("--session", type=Path, help="Verified signed pilot preparation")
    args = parser.parse_args()
    node = shutil.which("node")
    if not node:
        parser.exit(2, "Node is required for the offline smoke check.\n")
    try:
        smoke(_scripts(args), node)
    except (HarnessError, OSError, subprocess.TimeoutExpired):
        parser.exit(1, "Offline Spiresmith smoke check failed.\n")
    print("Spiresmith offline smoke check passed (two admitted, three denied, scores mapped).")


if __name__ == "__main__":
    main()
