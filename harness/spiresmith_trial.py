"""Prepare and explicitly start a separate Spiresmith 3.13.1 pilot."""
import argparse
import json
import os
import sys
from pathlib import Path

from . import cli, controlled, main_launcher, signing
from .asar import Archive, HarnessError, sha256
from .spiresmith_network import adapter


def verify_policy(manifest):
    signing._build_pins(manifest)
    if (type(manifest.get("spiresmith_pilot_version")) is not int
            or manifest["spiresmith_pilot_version"] != 1
            or manifest.get("spiresmith_adapter_sha256") != sha256(adapter())
            or manifest.get("spiresmith_policy_sha256") !=
            sha256(Path(__file__).with_name("spiresmith_policy.py").read_bytes())):
        raise HarnessError("Spiresmith pilot or prepared network policy does not match")


def verify_candidate(session):
    from .main_companion import _private_directory
    session = _private_directory(session)
    main_launcher._read(session / "signing.json")
    _, manifest, _ = cli._validate_launch_copy(session)
    controlled.proposal(session)
    verify_policy(manifest)
    return session


def prepare(source, destination):
    from .fullscreen_update import selected_session
    root, _, _ = main_launcher._prepared()
    legacy = selected_session(root)
    _, _, app = cli._validate_launch_copy(legacy)
    data = Archive((app / "Contents/Resources/app.asar").read_bytes())
    manifest = cli.prepare(source, destination, legacy_assets=data)
    verify_policy(manifest)
    return {"companion_version": manifest["companion_version"],
            "preview_assets": manifest["spiresmith_preview_assets"],
            "patched_entries": manifest["patched_entries"],
            "signing": signing.signing_proposal(destination)}


def main(argv=None):
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    staging = sub.add_parser("prepare")
    staging.add_argument("--companion-source", type=Path, required=True)
    staging.add_argument("--destination", type=Path, required=True)
    pilot = sub.add_parser("start")
    pilot.add_argument("--session", type=Path, required=True)
    pilot.add_argument("--confirm-cloud-synced", action="store_true")
    pilot.add_argument("--confirm-steam-account", action="store_true")
    pilot.add_argument("--share-spiresmith-reward-context", action="store_true",
                       help="Send identified current reward context to Untapped for scoring and quota")
    args = parser.parse_args(argv)
    try:
        if args.command == "prepare":
            print(json.dumps(prepare(args.companion_source, args.destination), indent=2))
            return 0
        if not sys.stdin.isatty() or not (
            args.share_spiresmith_reward_context and args.confirm_cloud_synced and args.confirm_steam_account
        ):
            raise HarnessError("Pilot requires an interactive terminal and the three explicit confirmations")
        from .desktop_launcher import session_lock
        root, _, _ = main_launcher._prepared()

        def confirm_steam():
            input("Backup verified. Open the intended Steam account and wait for Cloud. Press Return when ready. ")

        with session_lock(root):
            result = main_launcher.start(
                approved=True, cloud_confirmed=True, account_confirmed=True, seconds=20 * 60,
                confirm_steam=confirm_steam, spiresmith_session=args.session)
        print(json.dumps(result, indent=2))
        companion = result.get("companion", {})
        reward_response = any(row["route"] == "spiresmith_reward" and row["status"] == 200
                              for row in companion.get("gateway_counts", []))
        return 0 if reward_response and companion.get("failure_stage") == "NONE" else 1
    except main_launcher.LauncherError as error:
        print(f"Spiresmith pilot stopped [{error.code}]. {main_launcher.MESSAGES[error.code]}", file=sys.stderr)
        return 2
    except (HarnessError, OSError):
        print("Spiresmith pilot stopped during preparation or launch checks.", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
