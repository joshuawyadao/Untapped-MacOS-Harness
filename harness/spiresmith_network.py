"""Add the pilot's final queue-time decision to the existing fetch adapter."""
from pathlib import Path

from .asar import HarnessError

_ANCHOR = "            const original = await fetch(endpoint, {"
_GUARD = """            const destination = new URL(envelope.url);
            if (destination.hostname === "api.sts2.untapped.gg" &&
                ["/api/v1/spiresmith/tokens", "/api/v1/global-stats/sagemaker-card-reward/"].includes(destination.pathname) &&
                global.__untappedHarnessAuthorizeSpiresmith?.(envelope) !== true) {
              throw new Error("Spiresmith request no longer matches the active reward");
            }
"""


def adapter():
    source = Path(__file__).with_name("controlled_network.cjs").read_text()
    if source.count(_ANCHOR) != 1:
        raise HarnessError("Spiresmith queue guard anchor changed")
    return source.replace(_ANCHOR, _GUARD + _ANCHOR, 1).encode()
