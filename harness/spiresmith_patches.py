"""Pin and patch the reviewed 3.13.1 companion for reward-only Spiresmith."""

from pathlib import Path

from . import patches, remember_patch
from .asar import HarnessError
from .sts2_ui import patch_settings_ui


VERSION = "3.13.1-latest"
ASAR_SHA256 = "650f08c17dea7100bd1bcb1631d7e67d7f2b22fe3237d1af14f1711e35e0f752"
EXECUTABLE_SHA256 = "5fcce170a450ae259515cbca1015b8e21cc0454726f66b913c84a55b737c6a92"
FRAMEWORK_SHA256 = "1c3d30a2292bb6da7eb1bc3b60f03323bead0c5504951fd3a9dedca11fe93170"
SCRY_SHA256 = "8e808d46ff3bfe8f6dc01508eba4dab6f800f7ad2cbb84ad1786a77607f398d2"
SCRY = patches.SCRY
CORE = "dist/main/chunks/Core-Ddwugkl6.js"
MAIN = patches.MAIN
SERVICES = "dist/main/chunks/Services-sIT5ZxU8.js"
OVERLAY = "dist/renderer/assets/Sts2Overlay-tzKa_SjM.js"
RUNTIME = "dist/renderer/assets/ScryRuntime-CLT1P7TD.js"
SETTINGS_UI = "dist/renderer/assets/Main-CaBmpjV-.js"

_CONTROLLED = patches.CONTROLLED
_REWARD_PATH = "/api/v1/global-stats/sagemaker-card-reward/"
_TOKENS_PATH = "/api/v1/spiresmith/tokens"
_ORIGIN = "https://api.sts2.untapped.gg"

# Keep the manager's live native state on the trusted side of the IPC boundary.
# Rebuild the expected request from the current state so a queued request cannot
# carry a previous reward's data after the player leaves or the account changes.
_REWARD_GUARD = '''  harnessRewardContext() {
    if (process.env.UNTAPPED_HARNESS_SPIRESMITH !== "1" ||
        process.env.UNTAPPED_HARNESS_MAIN_ACCOUNT !== "1" ||
        process.env.UNTAPPED_HARNESS_CONTROLLED_ACCESS !== "1" ||
        global.__untappedHarnessMainSteamVerified !== true ||
        !this.isGameRunning() || !this.hasSpiresmithFeature() ||
        index.Settings.Instance.get("sts2.enableSpiresmith") !== true) return null;
    const settings = this.state.settings.value;
    const context = this.getPredictionContext();
    const game = this.state.nGame.value;
    if (!settings || settings.steamUserId !== process.env.UNTAPPED_HARNESS_EXPECTED_STEAM_ID ||
        !Number.isInteger(settings.currentProfile) ||
        String(settings.currentProfile) !== process.env.UNTAPPED_HARNESS_EXPECTED_PROFILE ||
        !context || context.gameMode !== GameMode.Standard || context.isCustomGame !== false ||
        context.playerCount !== 1 || !isRunInProgress(game, context) ||
        game.isCharacterSelectScreenOpen || game.isTraveling || game.isPeeking ||
        game.isMapOpen || game.isSubMenuOpen || game.isPreviewContainerOpen ||
        game.isInspectCardScreenOpen || game.isInspectRelicScreenOpen ||
        isCombatInProgressFor(game.room) || this.state.itemLayout.value?.source !== "cardReward" ||
        this.state.activeCardChoices.value?.source !== "cardReward") return null;
    return context;
  }
  harnessAuthorizeSpiresmith({ url, method, body }) {
    const context = this.harnessRewardContext();
    if (!context) return false;
    if (method === "GET" && body === null) {
      const settings = this.state.settings.value;
      return url === `REPLACE_ORIGINREPLACE_TOKENS?steam_id=${encodeURIComponent(settings.steamUserId)}&profile_id=${settings.currentProfile}&party_size=1`;
    }
    if (method !== "POST" || url !== "REPLACE_ORIGINREPLACE_REWARD" ||
        !this.canRequestPredictions(context, this.updateRunActivation(context))) return false;
    const params = this.getCardRewardParams(context);
    return !!params && body === JSON.stringify(buildSpiresmithParams(params));
  }
'''.replace("REPLACE_ORIGIN", _ORIGIN).replace("REPLACE_TOKENS", _TOKENS_PATH).replace("REPLACE_REWARD", _REWARD_PATH)

# Keep the vendor's local quota timer separate from dispatch. If it fires
# between rewards, remember the deferred refresh without making a request.
_QUOTA_REFRESH_PATCHES = (
    ('  subscriptionRequest = null;\n  isGameActive = false;',
     '  subscriptionRequest = null;\n  harnessQuotaRefreshDeferred = false;\n  isGameActive = false;'),
    ('  refreshSubscription() {\n    if (!this.canRefreshSubscription() || !this.state.settings.value?.steamUserId) {\n'
     '      return Promise.resolve();\n    }\n',
     '  refreshSubscription() {\n    if (!this.canRefreshSubscription() || !this.state.settings.value?.steamUserId) {\n'
     '      return Promise.resolve();\n    }\n'
     '    if (!this.harnessRewardContext()) {\n'
     '      this.harnessQuotaRefreshDeferred = true;\n'
     '      return Promise.resolve();\n'
     '    }\n'),
    ('    const refreshId = this.subscriptionRefreshId;\n    this.clearRefreshTimer();',
     '    if (this.failedRefreshRetry?.at > Date.now()) {\n'
     '      if (!this.refreshTimer) this.scheduleSubscriptionRefresh();\n'
     '      return Promise.resolve();\n'
     '    }\n'
     '    this.harnessQuotaRefreshDeferred = false;\n'
     '    const refreshId = this.subscriptionRefreshId;\n    this.clearRefreshTimer();'),
    ('      const data = await Services.Services.api.apis.sts2SpiresmithTokens.invoke({',
     '      if (!this.harnessRewardContext()) {\n'
     '        this.harnessQuotaRefreshDeferred = true;\n'
     '        return;\n'
     '      }\n'
     '      const data = await Services.Services.api.apis.sts2SpiresmithTokens.invoke({'),
    ('  refreshPredictions() {\n    const context = this.getPredictionContext();',
     '  refreshPredictions() {\n'
     '    if (this.harnessRewardContext() && (this.harnessQuotaRefreshDeferred ||\n'
     '        this.failedRefreshRetry || !this.state.spiresmithSubscription.value.tokens)) {\n'
     '      void this.refreshSubscription();\n'
     '    }\n'
     '    const context = this.getPredictionContext();'),
    ('    this.subscriptionRefreshId++;\n    this.subscriptionRequest = null;\n',
     '    this.subscriptionRefreshId++;\n    this.subscriptionRequest = null;\n'
     '    this.harnessQuotaRefreshDeferred = false;\n'),
    ('    if (this.failedRefreshRetry) {\n      refreshAt = Math.min(refreshAt, this.failedRefreshRetry.at);\n    }\n', ''),
    ('    if (!Number.isFinite(refreshAt)) {\n      return;\n    }\n    this.refreshTimer = setTimeout(',
     '    if (this.failedRefreshRetry) refreshAt = this.failedRefreshRetry.at;\n'
     '    if (!Number.isFinite(refreshAt)) {\n      return;\n    }\n    this.refreshTimer = setTimeout('),
)


_CORE_PATCHES = (
    ('    this.isGameRunning = isGameRunning;\n    this.nnDebug = new StatsQuery(',
     '    this.isGameRunning = isGameRunning;\n'
     '    global.__untappedHarnessAuthorizeSpiresmith = (request) => this.harnessAuthorizeSpiresmith(request);\n'
     '    this.nnDebug = new StatsQuery('),
    ('  canRefreshSubscription() {\n', _REWARD_GUARD + '  canRefreshSubscription() {\n'),
    *_QUOTA_REFRESH_PATCHES,
    ('  activateRun(run) {\n    const context = this.state.runContext.value;',
     '  activateRun(run) {\n    const context = this.harnessRewardContext();'),
    ('  maybeFetchNnDebug(context, access) {\n', '  maybeFetchNnDebug(context, access) {\n'
     f'    if ({_CONTROLLED}) return;\n'),
    ('  maybeFetchSpiresmithPredictions(context, access) {\n    clearTimeout(this.futureCardsDebounce);',
     '  maybeFetchSpiresmithPredictions(context, access) {\n    clearTimeout(this.futureCardsDebounce);\n'
     '    if (!context || context !== this.harnessRewardContext()) {\n'
     '      this.choicePredictions.clear();\n'
     '      return;\n'
     '    }'),
    ('    if (!isCombatInProgress || !this.state.spiresmithFutureCards.value?.lastAvailable) {',
     f'    if (!({_CONTROLLED}) && (!isCombatInProgress || !this.state.spiresmithFutureCards.value?.lastAvailable)) {{'),
    ('      if (activeCardChoices?.source === "cardReward" || activeCardChoices?.source === "bundle") {\n'
     '        this.recordCardRewardHistory(',
     f'      if (!({_CONTROLLED}) && (activeCardChoices?.source === "cardReward" || activeCardChoices?.source === "bundle")) {{\n'
     '        this.recordCardRewardHistory('),
    ('    return Services.Services.account.hasFeature("uc.sts2-spiresmith") || Services.Services.account.hasFeature("uc.sts2-nn-debug");',
     '    return Services.Services.account.hasFeature("uc.sts2-spiresmith");'),
    ('    index.ipcHandle("sts2.spiresmithUsage", (usage) => {',
     '    index.ipcHandle("sts2.spiresmithUsage", (usage) => {\n'
     f'      if ({_CONTROLLED}) return;'),
    ('      if (runContext) {\n        void this.spiresmithMetrics.observeRun(',
     f'      if (!({_CONTROLLED}) && runContext) {{\n        void this.spiresmithMetrics.observeRun('),
)

_REQUEST_HELPER = f'''function harnessIsPrivateSpiresmithRequest(destination) {{
  if (typeof destination !== "string") return false;
  const endpoint = destination.startsWith("{_ORIGIN}/") ? destination.slice({len(_ORIGIN)}) : destination;
  return endpoint === "{_REWARD_PATH}" || endpoint.startsWith("{_TOKENS_PATH}?");
}}
'''

_SERVICES_PATCHES = (
    ('async function fetchWithAccessToken(url2, initFn, tokenArgs) {', _REQUEST_HELPER +
     'async function fetchWithAccessToken(url2, initFn, tokenArgs) {\n'
     '  const privateSpiresmith = harnessIsPrivateSpiresmithRequest(url2);'),
    ('    const headers = init ? init.headers : {};\n    return fetch$1(url2, {',
     '    const headers = init ? init.headers : {};\n'
     '    if (privateSpiresmith && global.__untappedHarnessAuthorizeSpiresmith?.({\n'
     '      url: url2, method: init?.method ?? "GET", body: init?.body ?? null\n'
     '    }) !== true) throw new Error("Spiresmith request is unavailable for this reward");\n'
     '    return fetch$1(url2, {'),
    ('          const msg = `Failed to fetch protected resource at ${url2} after ${maxAttempts} attempts`;',
     '          const msg = privateSpiresmith ? "Spiresmith authorization failed" :\n'
     '            `Failed to fetch protected resource at ${url2} after ${maxAttempts} attempts`;'),
    ('        } else {\n          const text = await response.text();\n          log.warn(\n'
     '            `[OAuth.fetchWithAccessToken] Received HTTP',
     '        } else if (!privateSpiresmith) {\n          const text = await response.text();\n          log.warn(\n'
     '            `[OAuth.fetchWithAccessToken] Received HTTP'),
    ('    log.info(`[AuthenticationManager.fetchAuthenticatedApiWithInit] fetching ${endpoint}...`);',
     '    if (!harnessIsPrivateSpiresmithRequest(endpoint)) {\n'
     '      log.info(`[AuthenticationManager.fetchAuthenticatedApiWithInit] fetching ${endpoint}...`);\n'
     '    }'),
    ('    log.info(`[AuthenticationManager.fetchAuthenticatedApi] fetching ${endpoint}...`);',
     '    if (!harnessIsPrivateSpiresmithRequest(endpoint)) {\n'
     '      log.info(`[AuthenticationManager.fetchAuthenticatedApi] fetching ${endpoint}...`);\n'
     '    }'),
    ('  getDebugEntries(apiName) {\n    return Array.from(this.cache,',
     '  getDebugEntries(apiName) {\n'
     '    if (apiName === "sts2SpiresmithChoicePredictions" || apiName === "sts2SpiresmithTokens") return [];\n'
     '    return Array.from(this.cache,'),
    ('      const debug = { params: key, state: "loading" };',
     '      const privateSpiresmith = harnessIsPrivateSpiresmithRequest(url2);\n'
     '      const debug = { params: privateSpiresmith ? undefined : key, state: "loading" };'),
    ('            reject(reason);\n          };\n          const init = this.getRequestInit(key);',
     '            reject(privateSpiresmith ? new Error("Spiresmith request failed") : reason);\n'
     '          };\n          const init = this.getRequestInit(key);'),
    ('          log.verbose(msg);\n          return this.fetch(url2, init).then((result) => {',
     '          if (!privateSpiresmith) log.verbose(msg);\n'
     '          return this.fetch(url2, init).then((result) => {'),
    ('              log.info(`[CachedFetch.get] ${url2} ok (${elapsed} ms)`);',
     '              if (!privateSpiresmith) log.info(`[CachedFetch.get] ${url2} ok (${elapsed} ms)`);'),
    ('                log.warn(`[CachedFetch.get] Error resolving JSON for ${url2}: ${err}`);',
     '                if (!privateSpiresmith) log.warn(`[CachedFetch.get] Error resolving JSON for ${url2}: ${err}`);'),
    ('            } else {\n              result.json().then((json) => {\n                debug.response = json;',
     '            } else if (privateSpiresmith) {\n'
     '              doReject(new Error("Spiresmith request failed"));\n'
     '            } else {\n              result.json().then((json) => {\n                debug.response = json;'),
    ('          debug.response = response;\n          debug.duration',
     '          if (!privateSpiresmith) debug.response = response;\n          debug.duration'),
    ('      fetch: createSpiresmithFetch(["uc.sts2-spiresmith", "uc.sts2-nn-debug"], normalizeCardRewardPredictions),',
     '      fetch: createSpiresmithFetch(["uc.sts2-spiresmith"], normalizeCardRewardPredictions),'),
    ('  handleIpcEvent = async (_event, key, params) => {\n    try {',
     '  handleIpcEvent = async (_event, key, params) => {\n    try {\n'
     '      if (["sts2SpiresmithChoicePredictions", "sts2SpiresmithTokens",\n'
     '            "sts2SpiresmithFutureCards", "sts2NnDebug"].includes(key)) {\n'
     '        throw new Error("Spiresmith requests require the verified native game reader");\n'
     '      }'),
)


def _replace(source, anchors):
    for old, new in anchors:
        if source.count(old) != 1:
            raise HarnessError(f"Unexpected 3.13.1 patch anchor: {old.splitlines()[0].strip()}")
        source = source.replace(old, new, 1)
    return source


def patched_entries(archive):
    """Return the five guarded archive entries, leaving all other bytes unmodified."""
    core = _replace(archive.read(CORE).decode(), [*patches.CORE_PATCHES, *_CORE_PATCHES])
    services = _replace(archive.read(SERVICES).decode(), [*patches.SERVICES_PATCHES, *_SERVICES_PATCHES])
    main = _replace(archive.read(MAIN).decode(), patches.MAIN_PATCHES)
    runtime = archive.read(RUNTIME).decode()
    store_helper = Path(__file__).with_name("sts2_store_compat.cjs").read_text()
    runtime = _replace(runtime, (
        (patches.RUNTIME_STORE_GETTER_OLD, patches.RUNTIME_STORE_GETTER_NEW),
        (patches.RUNTIME_STORE_CLASS, store_helper + "\n" + patches.RUNTIME_STORE_CLASS),
    ))
    settings = patch_settings_ui(archive.read(SETTINGS_UI).decode())
    bootstrap = remember_patch.inject(Path(__file__).with_name("bootstrap.cjs").read_text())
    directive = '"use strict";\n'
    if not main.startswith(directive):
        raise HarnessError("3.13.1 main entry lost its strict-mode directive")
    main = directive + bootstrap + "\n" + main[len(directive):]
    return {CORE: core.encode(), MAIN: main.encode(), SERVICES: services.encode(),
            RUNTIME: runtime.encode(), SETTINGS_UI: settings.encode()}
