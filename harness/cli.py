"""Inspect, prepare, and diagnose a user-supplied macOS Untapped companion."""
import argparse
import json
import math
import os
import platform
import plistlib
import shlex
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from .asar import Archive, HarnessError, PREVIEW_ROOT, sha256
from .patches import (ASAR_SHA256, VERSION, OVERLAY, RUNTIME, SCRY, SCRY_SHA256,
                      EXECUTABLE_SHA256, FRAMEWORK_SHA256, patched_entries)
from .signing import (_build_pins, signing_proposal, sign_copy, expected_executable_hash,
                      verify_signed_copy)
from .process_identity import prepare_identity_probe

ROOT = Path(__file__).resolve().parents[1]
FUSE_SENTINEL = b"dL7pKGdnNz796PbbjQWNKmHXBZaB9tsX"


def write_json(path, value):
    path.write_text(json.dumps(value, indent=2) + "\n")


def read_json(path):
    return json.loads(path.read_text())


def inspect_app(app, *, spiresmith=False):
    if spiresmith:
        from . import spiresmith_patches as pilot
        version, archive_pin = pilot.VERSION, pilot.ASAR_SHA256
        overlay, runtime, reader_path = pilot.OVERLAY, pilot.RUNTIME, pilot.SCRY
        reader_pin, framework_pin, executable_pin = (
            pilot.SCRY_SHA256, pilot.FRAMEWORK_SHA256, pilot.EXECUTABLE_SHA256)
        patch = pilot.patched_entries
    else:
        version, archive_pin = VERSION, ASAR_SHA256
        overlay, runtime, reader_path = OVERLAY, RUNTIME, SCRY
        reader_pin, framework_pin, executable_pin = SCRY_SHA256, FRAMEWORK_SHA256, EXECUTABLE_SHA256
        patch = patched_entries
    app = app.resolve(strict=True)
    contents = app / "Contents"
    archive_bytes = (contents / "Resources/app.asar").read_bytes()
    if sha256(archive_bytes) != archive_pin:
        raise HarnessError("Unsupported archive hash; re-inspect a new release before changing pins")
    archive = Archive(archive_bytes)
    plist = plistlib.loads((contents / "Info.plist").read_bytes())
    if plist.get("CFBundleShortVersionString") != version:
        raise HarnessError("Companion version mismatch")
    patch(archive)  # All anchors must match before any copy or mutation.
    for path in (overlay, runtime):
        archive.read(path)
    native = contents / "Resources/app.asar.unpacked" / reader_path
    framework = contents / "Frameworks/Electron Framework.framework/Versions/A/Electron Framework"
    executable = contents / "MacOS/Untapped.gg Companion"
    wire_bytes = framework.read_bytes()
    if (sha256(native.read_bytes()) != reader_pin or sha256(wire_bytes) != framework_pin
            or sha256(executable.read_bytes()) != executable_pin):
        raise HarnessError("Native reader or Electron binary hash mismatch")
    wires = []
    position = 0
    while True:
        position = wire_bytes.find(FUSE_SENTINEL, position)
        if position < 0:
            break
        start = position + len(FUSE_SENTINEL)
        wire_version, length = wire_bytes[start:start + 2]
        wire = wire_bytes[start + 2:start + 2 + length].decode("ascii")
        wires.append({"version": wire_version, "wire": wire})
        position = start
    if wires != [{"version": 1, "wire": "10110001"}] * 2:
        raise HarnessError("Unexpected Electron fuse configuration")
    report = {
        "companion_version": version, "app_asar_sha256": archive_pin,
        "asar_header_sha256": sha256(archive.raw_header),
        "plist_header_hash_matches": plist.get("ElectronAsarIntegrity", {}).get(
            "Resources/app.asar", {}).get("hash") == sha256(archive.raw_header),
        "native_scry_sha256": sha256(native.read_bytes()), "electron_fuses": wires,
        "guarded_patches_match": True, "runtime": "UNTESTED",
    }
    if platform.system() == "Darwin":
        result = subprocess.run(["/usr/bin/codesign", "--verify", "--deep", "--strict", str(app)],
                                capture_output=True, text=True)
        report["source_signature_valid"] = result.returncode == 0
    return report, archive, plist


def prepare(app, destination, *, legacy_assets=None):
    app = app.resolve(strict=True)
    destination = destination.parent.resolve(strict=True) / destination.name
    if destination.exists() or destination.is_symlink():
        raise HarnessError("Session destination must be new")
    if destination.is_relative_to(ROOT) or destination.is_relative_to(app):
        raise HarnessError("Keep disposable vendor copies outside the repository and source app")
    report, archive, _ = (inspect_app(app) if legacy_assets is None else inspect_app(app, spiresmith=True))
    if platform.system() == "Darwin" and not report.get("source_signature_valid"):
        raise HarnessError("Source vendor signature is invalid; use a pristine official app")
    preview_assets = None
    if legacy_assets is None:
        replacements = patched_entries(archive)
    else:
        from . import spiresmith_assets, spiresmith_network, spiresmith_patches, spiresmith_preview
        from .sts2_preview_catalog import capture
        replacements = spiresmith_assets.patch_assets(
            archive, spiresmith_patches.patched_entries(archive), legacy_assets)
        preview_assets = capture()
        tab, overlay = spiresmith_assets.TAB, spiresmith_assets.OVERLAY
        tab_source, overlay_source = spiresmith_preview.patch_preview(
            replacements[tab].decode(), replacements[overlay].decode(), preview_assets.keys())
        replacements.update({tab: tab_source.encode(), overlay: overlay_source.encode()})
        report.update(spiresmith_pilot_version=1, ui_assets_version=2,
                      spiresmith_preview_assets=len(preview_assets),
                      spiresmith_adapter_sha256=sha256(spiresmith_network.adapter()),
                      spiresmith_policy_sha256=sha256((ROOT / "harness/spiresmith_policy.py").read_bytes()))
    patched_bytes = archive.rewrite(replacements, preview_assets=preview_assets)
    # Round-trip verify the rewritten offsets and content before touching disk.
    rewritten = Archive(patched_bytes)
    for path, content in replacements.items():
        if rewritten.read(path) != content:
            raise HarnessError("ASAR round-trip mismatch")
    if preview_assets and any(rewritten.read(f"{PREVIEW_ROOT}/{name}") != content
                              for name, content in preview_assets.items()):
        raise HarnessError("ASAR preview asset round-trip mismatch")
    destination.mkdir(mode=0o700)
    copy = destination / "Companion.app"
    shutil.copytree(app, copy, symlinks=True)
    target = copy / "Contents/Resources/app.asar"
    if target.is_symlink():
        raise HarnessError("Refusing to write through an ASAR symlink")
    # Atomic replacement cannot write through a resource hard link to the source.
    temporary = target.with_suffix(".harness-tmp")
    temporary.write_bytes(patched_bytes)
    os.replace(temporary, target)
    (destination / "profile").mkdir(mode=0o700)
    report.update({
        "schema": 1, "patched_asar_sha256": sha256(patched_bytes),
        "remember_login_version": 1,
        "remember_login_helper_sha256": sha256((ROOT / "harness/remember_keytar.cjs").read_bytes()),
        "controlled_access_version": 1, "controlled_preflight_version": 1, "reward_scale_capture": True,
        "sts2_store_compat_version": 1, "sts2_macos_settings_ui": True,
        "macos_fullscreen_version": 1,
        "macos_fullscreen_base_sha256": report.get("app_asar_sha256", ASAR_SHA256),
        "main_steam_guard_version": 1,
        "controlled_gateway_sha256": sha256((ROOT / "harness/gateway.py").read_bytes()),
        "controlled_network_sha256": sha256((ROOT / "harness/controlled_network.cjs").read_bytes()),
        "patched_entries": sorted(replacements), "vendor_bundle_seal": "INVALIDATED_BY_RESOURCE_PATCH",
        "signing_changed": False, "game_modified": False,
        "startup": "UNTESTED", "attachment": "UNTESTED", "state_reading": "UNTESTED",
        "overlay": "UNTESTED", "reward_comparison": "UNTESTED",
    })
    write_json(destination / "manifest.json", report)
    return report


def sandbox_profile(session, real_home):
    # SBPL strings use JSON-compatible quoting for these absolute local paths.
    return '\n'.join([
        '(version 1)', '(allow default)', '(deny network*)',
        '(allow network-inbound (local ip "localhost:*"))',
        '(allow network-outbound (remote ip "localhost:*"))',
        '(deny file-write*)',
        f'(deny file-read* (subpath {json.dumps(str(real_home))}))',
        f'(allow file-read* file-write* (subpath {json.dumps(str(session))}))',
        '(allow file-write* (literal "/dev/null"))',
        '(deny mach-lookup (global-name "com.apple.securityd"))', '',
    ])


def launch_environment(session):
    # Construct from scratch: no SUDO_USER, NODE_OPTIONS, API overrides, or credentials.
    return {
        "PATH": "/usr/bin:/bin:/usr/sbin:/sbin", "LANG": "en_US.UTF-8", "NODE_ENV": "production",
        "TMPDIR": str(session / "profile/temp"), "UC_TEST_SANDBOX_DIR": str(session / "profile"),
        "MAC_CHROMIUM_TMPDIR": str(session / "t"),
        "UC_TEST_SANDBOX_ID": "native-sts2-harness", "UC_SKIP_UPDATE_CHECKS": "1",
        "UNTAPPED_HARNESS_OFFLINE": "1",
    }


def stop_probe(process):
    """Terminate the whole probe group even when its leader exits first."""
    try:
        os.killpg(process.pid, signal.SIGTERM)
    except ProcessLookupError:
        pass
    try:
        process.wait(timeout=5)
    except subprocess.TimeoutExpired:
        pass
    # A reader/renderer may outlive its parent or ignore SIGTERM.
    try:
        os.killpg(process.pid, signal.SIGKILL)
    except ProcessLookupError:
        pass
    process.wait()


def _validate_launch_copy(session):
    if platform.system() != "Darwin":
        raise HarnessError("Launch requires macOS with sandbox-exec; there is no unsandboxed fallback")
    session = session.resolve(strict=True)
    report = read_json(session / "manifest.json")
    app = session / "Companion.app"
    if sha256((app / "Contents/Resources/app.asar").read_bytes()) != report["patched_asar_sha256"]:
        raise HarnessError("Prepared archive changed; create a new session")
    archive_pin, _, framework, reader_path, reader = _build_pins(report)
    if report.get("app_asar_sha256", archive_pin) != archive_pin:
        raise HarnessError("Prepared companion build is unsupported")
    binary_pins = {
        "MacOS/Untapped.gg Companion": expected_executable_hash(session, report),
        "Frameworks/Electron Framework.framework/Versions/A/Electron Framework": framework,
        "Resources/app.asar.unpacked/" + reader_path: reader,
    }
    for relative, expected in binary_pins.items():
        if sha256((app / "Contents" / relative).read_bytes()) != expected:
            raise HarnessError("Prepared native binary changed; create a new session")
    if (session / "profile").resolve() != session / "profile":
        raise HarnessError("Profile must not be a symlink to shared settings or saves")
    if (session / "signing.json").exists():
        verify_signed_copy(session)
    return session, report, app


def launch(session, seconds):
    session, report, app = _validate_launch_copy(session)
    # No silent continuation after terms: each CLI session is a single fresh startup probe.
    if (session / "launch.json").exists():
        raise HarnessError("Startup probes are single-use; prepare a fresh session")
    for directory in ("temp", "cache", "sessionData"):
        (session / "profile" / directory).mkdir(exist_ok=True)
    (session / "t").mkdir(mode=0o700, exist_ok=True)
    policy = session / "offline.sb"
    policy.write_text(sandbox_profile(session, Path.home().resolve()))
    exe = app / "Contents/MacOS/Untapped.gg Companion"
    command = ["/usr/bin/sandbox-exec", "-f", str(policy), str(exe),
               "--user-data-dir=" + str(session / "profile")]
    # The session path is local-only. Output may contain vendor diagnostics; never commit it.
    result = {"startup": "ATTEMPTED", "seconds_limit": seconds, "network": "LOOPBACK_ONLY"}
    write_json(session / "launch.json", result)
    with (session / "stdout.log").open("wb") as output:
        process = subprocess.Popen(command, cwd=session, env=launch_environment(session),
                                   stdout=output, stderr=subprocess.STDOUT, start_new_session=True)
        try:
            result["exit_code"] = process.wait(timeout=seconds)
        except subprocess.TimeoutExpired:
            result["time_limit_reached"] = True
        finally:
            # Close only this probe and its descendants, never another companion or game.
            stop_probe(process)
    write_json(session / "launch.json", result)
    return status(session)


def launch_outer(session, seconds, approved=False, target_pid=None, target_game=None, *, _controlled=None):
    """Fresh-profile retry with only the outer sandbox, after explicit approval."""
    if not approved:
        raise HarnessError("Explicit owner approval required for Chromium --no-sandbox")
    maximum = 300 if _controlled is not None else 60
    if type(seconds) is not int or not 1 <= seconds <= maximum:
        raise HarnessError(f"Companion launch limit is 1–{maximum} seconds")
    target_environment = {}
    if target_pid is not None or target_game is not None:
        if type(target_pid) is not int or target_pid <= 0 or target_game is None:
            raise HarnessError("Provide both a positive target PID and its copied executable")
        executable = Path(target_game).resolve(strict=True)
        row = subprocess.run(["/bin/ps", "-p", str(target_pid), "-o", "uid=,comm="],
                             capture_output=True, text=True, check=True, timeout=2).stdout.strip().split(None, 1)
        if len(row) != 2 or row[0] != str(os.getuid()) or row[1] != str(executable):
            raise HarnessError("Target PID, executable, or user differs from the requested game")
        target_environment = {"UNTAPPED_HARNESS_TARGET_PID": str(target_pid),
                              "UNTAPPED_HARNESS_TARGET_EXECUTABLE": str(executable),
                              "UNTAPPED_HARNESS_TARGET_UID": str(os.getuid())}
    session, manifest, app = _validate_launch_copy(session)
    if not (session / "signing.json").is_file():
        raise HarnessError("Outer-only startup requires the verified signed disposable copy")
    attempt = Path(tempfile.mkdtemp(prefix="outer-attempt-", dir=session))
    profile = attempt / "profile"
    profile.mkdir(mode=0o700)
    (profile / "temp").mkdir(mode=0o700)
    if target_environment:
        probe = prepare_identity_probe(profile)
        target_environment["UNTAPPED_HARNESS_IDENTITY_SHA256"] = probe["sha256"]
    (session / "t").mkdir(mode=0o700, exist_ok=True)
    write_json(attempt / "manifest.json", {
        **manifest, "prepared_session": str(session),
        "app_location": str(app), "profile_is_fresh": True,
    })
    policy = attempt / "offline.sb"
    policy.write_text(sandbox_profile(session, Path.home().resolve())
                      + '\n(allow network* (subpath ' + json.dumps(str(session)) + '))\n')
    environment = launch_environment(session)
    environment.update(target_environment)
    if _controlled is not None:
        if manifest.get("controlled_access_version") != 1:
            raise HarnessError("This companion lacks the controlled-access preparation")
        helper = profile / "controlled-network.cjs"
        helper_bytes = (ROOT / "harness/controlled_network.cjs").read_bytes()
        if sha256(helper_bytes) != manifest.get("controlled_network_sha256"):
            raise HarnessError("Controlled network adapter changed since preparation")
        helper.write_bytes(helper_bytes)
        helper.chmod(0o600)
        environment.update({"UNTAPPED_HARNESS_CONTROLLED_ACCESS": "1",
                            "UNTAPPED_HARNESS_GATEWAY_URL": _controlled.url,
                            "UNTAPPED_HARNESS_GATEWAY_KEY": _controlled.key,
                            "UNTAPPED_HARNESS_NETWORK_SHA256": sha256(helper.read_bytes())})
        print("Manual sign-in URL will be written privately to: " + str(profile / "manual-sign-in-url.txt"), flush=True)
        print("After Sign In, run in another Terminal: cat " + shlex.quote(str(profile / "manual-sign-in-url.txt")), flush=True)
        print("Use the companion Sign In button, then read that file in another Terminal and open its URL manually. Do not share the URL or raw logs.", flush=True)
    environment["UC_TEST_SANDBOX_DIR"] = str(profile)
    environment["TMPDIR"] = str(profile / "temp")
    command = ["/usr/bin/sandbox-exec", "-f", str(policy),
               str(app / "Contents/MacOS/Untapped.gg Companion"),
               "--user-data-dir=" + str(profile), "--no-sandbox"]
    result = {"startup": "ATTEMPTED", "seconds_limit": seconds,
              "chromium_sandbox": False, "outer_sandbox_retained": True,
              "network": "LOOPBACK_AND_SESSION_UNIX", "fresh_profile": True}
    if _controlled is not None:
        result.update({"network": "LOCAL_ALLOWLIST_GATEWAY", "manual_oauth": True,
                       "raw_logs_private": True, "post_auth_limit": 45})
    write_json(attempt / "launch.json", result)
    with (attempt / "stdout.log").open("xb") as output:
        process = subprocess.Popen(command, cwd=session, env=environment,
                                   stdout=output, stderr=subprocess.STDOUT, start_new_session=True)
        try:
            if _controlled is None:
                result["exit_code"] = process.wait(timeout=seconds)
            else:
                deadline = time.monotonic() + seconds
                authenticated = False
                while True:
                    exit_code = process.poll()
                    if exit_code is not None:
                        result["exit_code"] = exit_code
                        break
                    if not authenticated and any(event.get("event") == "authenticated" for event in load_events(attempt)):
                        authenticated = True
                        result["authenticated_event_observed"] = True
                        deadline = min(deadline, time.monotonic() + 45)
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        result["time_limit_reached"] = True
                        break
                    try:
                        result["exit_code"] = process.wait(timeout=min(0.5, remaining))
                        break
                    except subprocess.TimeoutExpired:
                        pass
        except subprocess.TimeoutExpired:
            result["time_limit_reached"] = True
        finally:
            stop_probe(process)
    write_json(attempt / "launch.json", result)
    report = {**status(attempt), "attempt_dir": str(attempt)}
    write_json(attempt / "report.json", report)
    return report


def load_events(session):
    path = session / "profile/events.jsonl"
    if not path.exists():
        return []
    if path.stat().st_size > 2 * 1024 * 1024:
        raise HarnessError("Diagnostic events exceed the bounded input limit")
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]


def status(session):
    events = load_events(session)
    names = {event.get("event") for event in events}
    log_path = session / "profile/log.log"
    log_text = log_path.read_text(errors="replace") if log_path.exists() else ""
    terms_seen = "[Core] Showing Terms of Service" in log_text
    stdout_path = session / "stdout.log"
    stdout = stdout_path.read_text(errors="replace") if stdout_path.exists() else ""
    blockers = []
    if "Failed to create socket directory" in stdout:
        blockers.append("singleton_socket_directory")
    if "sandbox initialization failed: Operation not permitted" in stdout:
        blockers.append("child_sandbox_initialization")
    core_initialized = "[Core] Fully initialized" in log_text
    return {
        "static_inspection": "VERIFIED" if (session / "manifest.json").exists() else "UNTESTED",
        "startup": "ELECTRON_READY" if "ready" in names else "BOOTSTRAP_ONLY" if "bootstrap" in names else "NOT_OBSERVED",
        "startup_blockers": blockers,
        "companion_initialization": "CORE_INITIALIZED_LOGGED" if core_initialized else "TERMS_LOGGED" if terms_seen else "NOT_OBSERVED",
        "window_detection": "OBSERVED" if "window-detected" in names else "UNTESTED",
        "attachment": "CONNECT_ACKNOWLEDGED" if "reader-connected" in names else "ATTEMPTED" if "attach-attempt" in names else "UNTESTED",
        "state_reading": "REWARD_EVENT_OBSERVED" if "reward" in names else "UNTESTED",
        "settings_reading": "OBSERVED" if "settings-read" in names else "NOT_OBSERVED",
        "overlay_window": "SHOW_RECORDED" if "overlay-show" in names else "RENDERER_READY" if "overlay-ready" in names else "NOT_OBSERVED",
        "overlay": "UNTESTED_REQUIRES_VISUAL_CHECK",
        "reward_comparison": "UNTESTED_USE_COMPARE_REWARD",
        "terms_screen_logged": terms_seen,
        "settings_property_error": "CloudSaveStore" in log_text and "No such property" in log_text,
        "public_data_cache_missing": "No cache." in log_text,
        "launch": read_json(session / "launch.json") if (session / "launch.json").exists() else None,
    }


def validate_cards(cards):
    if not isinstance(cards, list) or not 1 <= len(cards) <= 20:
        raise HarnessError("Reward must contain 1–20 cards")
    keys = ("cx", "cy", "width", "height")
    for card in cards:
        if not isinstance(card, dict) or not isinstance(card.get("id"), str) or not card["id"]:
            raise HarnessError("Each reward card needs an ID")
        if type(card.get("upgradeLevel")) is not int or card["upgradeLevel"] < 0:
            raise HarnessError("Each reward card needs a nonnegative integer upgradeLevel")
        for key in keys:
            value = card.get(key)
            if type(value) not in (int, float) or not math.isfinite(value) or not 0 <= value <= 1:
                raise HarnessError("Reward geometry must be finite normalized coordinates")
        if card["width"] <= 0 or card["height"] <= 0:
            raise HarnessError("Reward card dimensions must be positive")
        if "scaleX" in card or "scaleY" in card:
            for key in ("scaleX", "scaleY"):
                value = card.get(key)
                if type(value) not in (int, float) or not math.isfinite(value) or not 0 < abs(value) <= 16:
                    raise HarnessError("Reward scale requires a finite nonzero scaleX/scaleY pair")
    return sorted(cards, key=lambda card: (card["cx"], card["cy"]))


def compare_reward(events, expected, reward_index):
    rewards = [(i, event) for i, event in enumerate(events) if event.get("event") == "reward"]
    if reward_index < 0 or reward_index >= len(rewards):
        raise HarnessError("No reward at the requested zero-based index")
    position, reward = rewards[reward_index]
    required = ["bootstrap", "ready", "window-detected", "attach-attempt", "reader-connected"]
    cursor = 0
    for event in events[:position]:
        if cursor < len(required) and event.get("event") == required[cursor]:
            cursor += 1
    if cursor != len(required):
        raise HarnessError("Reward lacks preceding startup/detection/connection evidence")
    actual = validate_cards(reward.get("cards"))
    wanted = validate_cards(expected.get("cards"))
    space = expected.get("geometry_space", "legacy-raw")
    if space not in ("legacy-raw", "rendered-hitbox"):
        raise HarnessError("Unknown reward geometry space")
    if space == "rendered-hitbox":
        if any("scaleX" not in card or "scaleY" not in card for card in actual):
            raise HarnessError("Rendered comparison requires native scale evidence; legacy capture is incomplete")
        actual = [{**card, "width": card["width"] * abs(card["scaleX"]),
                   "height": card["height"] * abs(card["scaleY"])} for card in actual]
    differences = []
    if len(actual) != len(wanted):
        differences.append("card count")
    for i, (left, right) in enumerate(zip(actual, wanted)):
        for key in ("id", "upgradeLevel"):
            if left[key] != right[key]:
                differences.append(f"card {i}: {key}")
        for key in ("cx", "cy", "width", "height"):
            if abs(left[key] - right[key]) > 0.03:
                differences.append(f"card {i}: {key}")
    return {"reward_index": reward_index, "matches": not differences, "differences": differences,
            "overlay": "UNTESTED_REQUIRES_VISUAL_CHECK", "recommendations": "UNTESTED",
            "geometry_verification": "SCALED_HITBOX_COMPARISON" if space == "rendered-hitbox" else "RAW_ONLY_INCOMPLETE"}


def main(argv=None):
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    inspect_parser = sub.add_parser("inspect", help="Verify pinned archive without running vendor code")
    inspect_parser.add_argument("app", type=Path)
    prep = sub.add_parser("prepare", help="Create a fresh disposable patched companion session")
    prep.add_argument("app", type=Path)
    prep.add_argument("session", type=Path)
    proposal = sub.add_parser("signing-proposal", help="Describe a per-copy signing change without executing it")
    proposal.add_argument("session", type=Path)
    sign = sub.add_parser("sign-copy", help="Only after explicit owner approval: ad-hoc sign the outer companion")
    sign.add_argument("session", type=Path)
    sign.add_argument("--approve-ad-hoc-signing", action="store_true")
    start = sub.add_parser("launch", help="Run one bounded offline startup probe; never starts the game")
    start.add_argument("session", type=Path)
    start.add_argument("--seconds", type=int, default=20, choices=range(1, 61), metavar="1..60")
    outer = sub.add_parser("launch-outer", help="Only after approval: fresh-profile startup retaining the outer sandbox")
    outer.add_argument("session", type=Path)
    outer.add_argument("--seconds", type=int, default=45, choices=range(1, 61), metavar="1..60")
    outer.add_argument("--approve-outer-sandbox-only", action="store_true")
    outer.add_argument("--target-pid", type=int)
    outer.add_argument("--target-game", type=Path, help="Exact copied game executable for the target PID")
    report = sub.add_parser("status")
    report.add_argument("session", type=Path)
    compare = sub.add_parser("compare-reward")
    compare.add_argument("session", type=Path)
    compare.add_argument("expected", type=Path)
    compare.add_argument("--reward-index", type=int, required=True)
    args = parser.parse_args(argv)
    try:
        if args.command == "inspect":
            result = inspect_app(args.app)[0]
        elif args.command == "prepare":
            result = prepare(args.app, args.session)
        elif args.command == "signing-proposal":
            result = signing_proposal(args.session)
        elif args.command == "sign-copy":
            result = sign_copy(args.session, approved=args.approve_ad_hoc_signing)
        elif args.command == "launch":
            result = launch(args.session, args.seconds)
        elif args.command == "launch-outer":
            if args.target_pid is None and args.target_game is None:
                result = launch_outer(args.session, args.seconds, approved=args.approve_outer_sandbox_only)
            else:
                result = launch_outer(args.session, args.seconds, approved=args.approve_outer_sandbox_only,
                                      target_pid=args.target_pid, target_game=args.target_game)
        elif args.command == "status":
            result = status(args.session)
        else:
            result = compare_reward(load_events(args.session), read_json(args.expected), args.reward_index)
        print(json.dumps(result, indent=2))
        launch_exit = (result.get("launch") or {}).get("exit_code", 0)
        failed_startup = args.command in ("launch", "launch-outer") and (
            result.get("startup") != "ELECTRON_READY" or bool(result.get("startup_blockers"))
            or launch_exit not in (None, 0))
        return 1 if result.get("matches") is False or failed_startup else 0
    except (HarnessError, OSError, ValueError, KeyError, subprocess.SubprocessError) as error:
        print(f"Harness stopped: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
