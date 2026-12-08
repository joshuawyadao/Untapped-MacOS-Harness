"""Copied-game orchestration is exercised with synthetic data and processes only."""
import contextlib
import io
import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from harness import main_companion, main_launcher as launcher, progress_backup
from harness.asar import HarnessError, sha256
from harness.supervision_diagnostics import SupervisionDiagnostics


class MainLauncherTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.home = Path(self.temporary.name).resolve()
        self.root = self.home / "workspace"
        self.root.mkdir(mode=0o700)
        for name in ("backups", "runs", "preferences"):
            (self.root / name).mkdir(mode=0o700)
        (self.root / "companion").mkdir(mode=0o700)
        launcher._write(self.root / "companion/manifest.json", {"patched_asar_sha256": "synthetic"})
        self.binding = {"steam_id": "12345678901234567", "profile": 1}
        launcher._write(self.root / "main-proposal.json", {"proposal_only": True})
        launcher._write(self.root / "activation.json", {"schema": 1, "copied_apps_signed": True,
            "proposal_sha256": sha256((self.root / "main-proposal.json").read_bytes())})

    def patches(self, *, changed=False, startup_failed=False):
        stack = contextlib.ExitStack()
        self.addCleanup(stack.close)
        order = []
        stack.enter_context(patch.object(launcher, "_prepared", return_value=(self.root, self.home, self.binding)))
        stack.enter_context(patch.object(launcher, "_source", side_effect=lambda *a, **kw: order.append("source")))
        stack.enter_context(patch.object(launcher.game_debug, "verify"))
        stack.enter_context(patch.object(launcher.cli, "_validate_launch_copy"))
        stack.enter_context(patch.object(launcher, "_closed", side_effect=lambda: order.append("closed")))
        stack.enter_context(patch.object(launcher, "_steam_ready", side_effect=lambda: order.append("steam")))
        stack.enter_context(patch.object(progress_backup, "create_backup", side_effect=lambda *a: order.append("backup") or {"files": 2, "bytes": 10, "verified": True}))
        stack.enter_context(patch.object(progress_backup, "verify_backup", side_effect=lambda *a: order.append("verify")))
        def unchanged(*args):
            order.append("unchanged")
            if changed:
                raise HarnessError("private-path")
        stack.enter_context(patch.object(progress_backup, "assert_source_unchanged", side_effect=unchanged))
        process = Mock(pid=2468)
        process.poll.return_value = None
        stack.enter_context(patch.object(launcher.live_inventory, "prepare", return_value=contextlib.nullcontext(None)))
        popen = stack.enter_context(patch.object(launcher.subprocess, "Popen", side_effect=lambda *a, **kw: order.append("launch") or process))
        waiter = stack.enter_context(patch.object(launcher, "_wait_for_steam",
                        side_effect=launcher.LauncherError("STEAM_STARTUP_FAILED") if startup_failed else None,
                        return_value=2468))
        companion = stack.enter_context(patch.object(main_companion, "run", return_value={"account_verified": True}))
        return order, process, popen, waiter, companion

    def start(self, confirm=None):
        return launcher.start(approved=True, cloud_confirmed=True, account_confirmed=True,
                              confirm_steam=confirm or (lambda: None), seconds=7200)

    def test_no_activation_or_live_approvals_never_reaches_user_data(self):
        with patch.object(launcher, "_prepared") as prepared:
            with self.assertRaisesRegex(launcher.LauncherError, "confirmations"):
                launcher.start()
            prepared.assert_not_called()
        with patch.object(launcher, "_prepared") as prepared:
            with self.assertRaises(launcher.LauncherError):
                launcher.activate(approved=False)
            prepared.assert_not_called()

    def test_main_proposal_discloses_long_session_without_test_auth_cutoff(self):
        with patch.object(launcher.controlled, "proposal", return_value={"maximum_seconds": 300,
                       "post_auth_maximum_seconds": 45, "gateway_sha256": "fixed"}):
            review = launcher._gateway_review(self.root)
        self.assertEqual(review["default_seconds"], 14400)
        self.assertEqual(review["maximum_seconds"], 28800)
        self.assertIsNone(review["post_auth_maximum_seconds"])
        self.assertFalse(review["authentication_shortens_session"])
        self.assertEqual(review["gateway_sha256"], "fixed")

    def test_missing_activation_stops_before_backup_or_game(self):
        (self.root / "activation.json").unlink()
        with patch.object(launcher, "_prepared", return_value=(self.root, self.home, self.binding)), \
             patch.object(progress_backup, "create_backup") as backup:
            with self.assertRaises(launcher.LauncherError) as error:
                self.start()
        self.assertEqual(error.exception.code, "ACTIVATION_REQUIRED")
        backup.assert_not_called()

    def test_backup_confirm_steam_and_recheck_precede_launch(self):
        order, process, popen, _, companion = self.patches()
        with contextlib.redirect_stdout(io.StringIO()) as output:
            result = self.start(lambda: order.append("owner"))
        self.assertEqual(order, ["closed", "backup", "verify", "owner", "steam", "source", "unchanged", "source", "launch"])
        command = popen.call_args.args[0]
        options = popen.call_args.kwargs
        self.assertIn("--force-steam=on", command)
        self.assertIn("--nomods", command)
        self.assertNotIn("sandbox-exec", command)
        self.assertEqual(options["env"]["SteamAppId"], launcher.APP_ID)
        self.assertNotIn("NODE_OPTIONS", options["env"])
        self.assertEqual((options["cwd"] / "steam_appid.txt").read_text().strip(), launcher.APP_ID)
        self.assertEqual(companion.call_args.kwargs["expected_steam_id"], self.binding["steam_id"])
        self.assertEqual(companion.call_args.kwargs["expected_profile"], 1)
        self.assertTrue(result["game_left_running"])
        self.assertNotIn(self.binding["steam_id"], json.dumps(result) + output.getvalue())
        process.kill.assert_not_called()
        process.terminate.assert_not_called()

    def test_unlimited_start_forwards_ready_callback_and_guarded_owner_stop(self):
        _, process, _, _, companion = self.patches()
        ready = Mock()
        store = Mock()
        owner = Mock(side_effect=[None, None, "OWNER_STOP"])
        with patch.object(launcher, "_target", return_value=2468), \
             contextlib.redirect_stdout(io.StringIO()):
            launcher.start(approved=True, cloud_confirmed=True, account_confirmed=True,
                           confirm_steam=lambda: None, seconds=None, should_stop=owner,
                           on_companion_ready=ready, remember_store=store)
        self.assertIsNone(companion.call_args.kwargs["seconds"])
        self.assertIs(companion.call_args.kwargs["on_companion_ready"], ready)
        self.assertIs(companion.call_args.kwargs["remember_store"], store)
        with patch.object(launcher, "_target", return_value=2468):
            self.assertEqual(companion.call_args.kwargs["should_stop"](), "OWNER_STOP")
        owner.assert_called()
        process.kill.assert_not_called()

    def test_everyday_spiresmith_revalidates_same_manifest_and_has_no_deadline(self):
        from harness.game_builds import V0_111_1
        _, process, popen, _, companion = self.patches()
        digest = "a" * 64
        selected = self.root / "companion-spiresmith-v1"
        with patch("harness.spiresmith_install.select", return_value=selected) as select, \
             patch("harness.game_update.verify_selected_game", return_value=(self.root / "game", V0_111_1)), \
             contextlib.redirect_stdout(io.StringIO()):
            launcher.start(approved=True, cloud_confirmed=True, account_confirmed=True,
                           confirm_steam=lambda: None, seconds=None, should_stop=lambda: None,
                           spiresmith_manifest_sha256=digest)
        self.assertEqual([call.args for call in select.call_args_list], [(self.root, digest)] * 2)
        self.assertEqual(companion.call_args.args[0], selected)
        self.assertIsNone(companion.call_args.kwargs["seconds"])
        policy = companion.call_args.kwargs["reward_policy"]
        guard = companion.call_args.kwargs["should_stop"]
        with patch.object(launcher.os, "getpgid", return_value=2468), \
             patch.object(launcher, "_target", side_effect=[subprocess.TimeoutExpired("inventory", 2), 2468]):
            self.assertTrue(policy._game_active())
            with self.assertRaises(subprocess.TimeoutExpired):
                guard()
            self.assertFalse(policy._game_active())
            self.assertIsNone(guard())
            self.assertTrue(policy._game_active())
        process.kill.assert_not_called()
        popen.assert_called_once()

    def test_everyday_spiresmith_fails_closed_if_prepared_copy_changes(self):
        from harness.game_builds import V0_111_1
        _, _, popen, _, companion = self.patches()
        with patch("harness.spiresmith_install.select", side_effect=[self.root, HarnessError("manifest changed")]), \
             patch("harness.game_update.verify_selected_game", return_value=(self.root / "game", V0_111_1)):
            with self.assertRaises(launcher.LauncherError) as error:
                launcher.start(approved=True, cloud_confirmed=True, account_confirmed=True,
                               confirm_steam=lambda: None, seconds=None, should_stop=lambda: None,
                               spiresmith_manifest_sha256="a" * 64)
        self.assertEqual(error.exception.code, "PREPARATION_INVALID")
        popen.assert_not_called()
        companion.assert_not_called()

    def test_everyday_spiresmith_closes_scoring_if_live_guard_fails(self):
        from harness.game_builds import V0_111_1
        _, process, _, _, companion = self.patches()
        with patch("harness.spiresmith_install.select", return_value=self.root), \
             patch("harness.game_update.verify_selected_game",
                   return_value=(self.root / "game", V0_111_1)), \
             patch.object(launcher.os, "getpgid", return_value=process.pid), \
             contextlib.redirect_stdout(io.StringIO()):
            for failure in ("inventory", "owner"):
                with self.subTest(failure=failure):
                    owner = Mock(return_value=None)
                    launcher.start(approved=True, cloud_confirmed=True, account_confirmed=True,
                                   confirm_steam=lambda: None, seconds=None, should_stop=owner,
                                   spiresmith_manifest_sha256="a" * 64)
                    guard = companion.call_args.kwargs["should_stop"]
                    policy = companion.call_args.kwargs["reward_policy"]
                    self.assertTrue(policy._game_active())
                    with patch.object(launcher, "_target", return_value=process.pid) as target:
                        if failure == "inventory":
                            error = subprocess.CalledProcessError(1, "native inventory fixture")
                            target.side_effect = error
                        else:
                            error = HarnessError("owner callback fixture")
                            owner.side_effect = error
                        with self.assertRaises(type(error)) as caught:
                            guard()
                    self.assertIs(caught.exception, error)
                    self.assertFalse(policy._game_active())
        process.kill.assert_not_called()
        process.terminate.assert_not_called()

    def test_owner_stop_after_confirmation_prevents_game_launch(self):
        _, _, popen, _, companion = self.patches()
        with self.assertRaises(KeyboardInterrupt):
            launcher.start(approved=True, cloud_confirmed=True, account_confirmed=True,
                           confirm_steam=lambda: None, seconds=None,
                           should_stop=lambda: "OWNER_STOP")
        popen.assert_not_called()
        companion.assert_not_called()

    def test_owner_stop_during_revalidation_prevents_game_launch(self):
        _, _, popen, _, companion = self.patches()
        reasons = iter([None, "OWNER_STOP"])
        with self.assertRaises(KeyboardInterrupt):
            launcher.start(approved=True, cloud_confirmed=True, account_confirmed=True,
                           confirm_steam=lambda: None, seconds=None,
                           should_stop=lambda: next(reasons))
        popen.assert_not_called()
        companion.assert_not_called()

    def test_game_guard_precedes_owner_stop(self):
        _, _, _, _, companion = self.patches()
        owner = Mock(return_value=None)
        with patch.object(launcher, "_target", return_value=None), \
             contextlib.redirect_stdout(io.StringIO()):
            launcher.start(approved=True, cloud_confirmed=True, account_confirmed=True,
                           confirm_steam=lambda: None, should_stop=owner)
        # The owner callback runs twice before launch, but the live guard must win in supervision.
        before = owner.call_count
        with patch.object(launcher, "_target", return_value=None):
            self.assertEqual(companion.call_args.kwargs["should_stop"](), "TARGET_CONFLICT")
        self.assertEqual(owner.call_count, before)

    def test_changed_progress_never_launches_or_restores(self):
        _, process, popen, _, companion = self.patches(changed=True)
        with self.assertRaises(launcher.LauncherError) as error:
            self.start()
        self.assertEqual(error.exception.code, "PROGRESS_CHANGED")
        popen.assert_not_called()
        companion.assert_not_called()
        process.kill.assert_not_called()

    def test_steam_update_during_owner_confirmation_never_launches(self):
        _, _, popen, _, companion = self.patches()
        with patch.object(launcher, "_source", side_effect=launcher.LauncherError("SOURCE_CHANGED")):
            with self.assertRaises(launcher.LauncherError) as error:
                self.start()
        self.assertEqual(error.exception.code, "SOURCE_CHANGED")
        popen.assert_not_called()
        companion.assert_not_called()

    def test_startup_failure_never_attaches_or_kills_game(self):
        _, process, _, _, companion = self.patches(startup_failed=True)
        with contextlib.redirect_stdout(io.StringIO()) as output, self.assertRaises(launcher.LauncherError):
            self.start()
        companion.assert_not_called()
        process.kill.assert_not_called()
        process.terminate.assert_not_called()
        self.assertIn("Quit it normally", output.getvalue())

    def test_steam_markers_are_boolean_evidence_not_an_account_export(self):
        log = self.root / "game.log"
        log.write_text("private-user-and-token\n" + launcher.STEAM_OK + "\n" + launcher.CLOUD_STORE + "True, app: True")
        result = launcher._steam_status(log)
        self.assertEqual(result, {"initialized": True, "cloud_store_enabled_logged": True, "failed": False})
        log.write_text(launcher.STEAM_FAILURES[0])
        self.assertTrue(launcher._steam_status(log)["failed"])
        self.assertNotIn("private-user", json.dumps(result))

    def test_progress_selection_requires_a_single_private_namespace_and_real_profile(self):
        data = self.home / "data"
        for number in (0, 1):
            (data / "steam" / self.binding["steam_id"] / f"profile{number}").mkdir(parents=True)
        with self.assertRaises(launcher.LauncherError):
            launcher._progress(data)
        self.assertEqual(launcher._progress(data, 1), (self.binding["steam_id"], 1))
        (data / "steam" / "987" / "profile1").mkdir(parents=True)
        with self.assertRaises(launcher.LauncherError):
            launcher._progress(data, 1)

    def test_steam_and_target_process_guards_preserve_identity(self):
        with patch.object(launcher, "_inventory", return_value=[(1, os.getuid(), "/Steam.app/steam", True)]):
            with self.assertRaises(launcher.LauncherError):
                launcher._closed()
            launcher._steam_ready()
        expected = self.root / "copied-game"
        rows = [(5, os.getuid(), str(expected), False), (7, os.getuid(), "/Steam.app/steam", True)]
        with patch.object(launcher, "_inventory", return_value=rows), patch.object(launcher.os, "getpgid", return_value=5):
            self.assertEqual(launcher._target(expected, 5), 5)
            with self.assertRaises(launcher.LauncherError):
                launcher._target(expected, 9)

    def test_live_session_uses_native_inventory_and_validates_every_candidate(self):
        _, process, _, _, companion = self.patches()
        inventory = Mock()
        with patch.object(launcher.live_inventory, "prepare", return_value=contextlib.nullcontext(inventory)), \
             contextlib.redirect_stdout(io.StringIO()):
            self.start()
        args = companion.call_args.kwargs
        game = (process.pid, os.getuid(), str(args['target_game']), False)
        foreign_steam = (7, os.getuid() + 1, "/Steam.app/Contents/MacOS/steam_osx", True)
        foreign_game = (8, os.getuid() + 1, game[2], False)
        other_copy = (9, os.getuid(), "/different/Slay the Spire 2", False)
        duplicate = (10, *game[1:])

        with patch.object(launcher, "_inventory") as legacy, \
             patch.object(launcher.os, "getpgid", return_value=process.pid) as group:
            inventory.return_value = [game]
            self.assertIsNone(args['should_stop']())
            group.assert_called_once_with(process.pid)
            for extra in (foreign_steam, foreign_game, other_copy, duplicate):
                with self.subTest(candidate=extra[0]):
                    inventory.return_value = [game, extra]
                    self.assertEqual(args['should_stop'](), "TARGET_CONFLICT")
            group.return_value = process.pid + 1
            inventory.return_value = [game]
            self.assertEqual(args['should_stop'](), "TARGET_CONFLICT")
            legacy.assert_not_called()

    def test_cli_errors_are_fixed_and_do_not_expose_private_exceptions(self):
        output = io.StringIO()
        with patch.object(launcher, "proposal", side_effect=OSError("private-path-secret")), contextlib.redirect_stderr(output):
            code = launcher.main(["proposal"])
        self.assertEqual(code, 2)
        self.assertIn("INSPECTION_FAILED", output.getvalue())
        self.assertNotIn("private-path-secret", output.getvalue())

    def test_cli_start_does_not_report_failure_as_success(self):
        args = ["start", "--approve-main-account-launch", "--confirm-cloud-synced", "--confirm-steam-account"]
        with patch.object(launcher.sys.stdin, "isatty", return_value=True), \
             patch.object(launcher, "start", return_value={"companion": {"failure_stage": "LAUNCH"}}), \
             contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(launcher.main(args), 1)

    def test_cli_start_only_accepts_normal_stop_reasons(self):
        args = ["start", "--approve-main-account-launch", "--confirm-cloud-synced", "--confirm-steam-account"]
        outcomes = {"GAME_EXIT": 0, "COMPANION_EXITED": 0, "SESSION_LIMIT_REACHED": 0,
                    "TARGET_CONFLICT": 1, "STEAM_ACCOUNT_MISMATCH": 1, "COMPANION_CRASHED": 1,
                    "UNKNOWN": 1, None: 1}
        for reason, expected in outcomes.items():
            with self.subTest(reason=reason):
                companion = {"authenticated": True, "steam_account_verified": True,
                             "failure_stage": "NONE", "gateway_cleanup_complete": True,
                             "companion_group_cleanup_complete": True}
                if reason is not None:
                    companion["reason"] = reason
                with patch.object(launcher.sys.stdin, "isatty", return_value=True), \
                     patch.object(launcher, "start", return_value={"companion": companion}), \
                     contextlib.redirect_stdout(io.StringIO()):
                    self.assertEqual(launcher.main(args), expected)

    def test_cli_unlimited_duration_and_exclusive_minutes(self):
        args = ["start", "--approve-main-account-launch", "--confirm-cloud-synced",
                "--confirm-steam-account", "--until-game-exit"]
        with patch.object(launcher.sys.stdin, "isatty", return_value=True), \
             patch.object(launcher, "start", return_value={"companion": {}}) as start, \
             contextlib.redirect_stdout(io.StringIO()):
            launcher.main(args)
        self.assertIsNone(start.call_args.kwargs["seconds"])
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            launcher.main(args + ["--minutes", "5"])

    def test_owner_stop_succeeds_only_after_clean_cleanup(self):
        args = ["start", "--approve-main-account-launch", "--confirm-cloud-synced",
                "--confirm-steam-account"]
        report = {"reason": "OWNER_STOP", "failure_stage": "NONE",
                  "gateway_cleanup_complete": True, "companion_group_cleanup_complete": True}
        with patch.object(launcher.sys.stdin, "isatty", return_value=True), \
             patch.object(launcher, "start", return_value={"companion": report}), \
             contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(launcher.main(args), 0)
            report["failure_stage"] = "HARVEST"
            self.assertEqual(launcher.main(args), 1)

    def test_game_disappearance_preserves_exit_status_and_rejects_crashes(self):
        for exit_code, reason in ((0, "GAME_EXIT"), (1, "GAME_CRASHED"),
                                  (-11, "GAME_CRASHED"), (None, "TARGET_CONFLICT")):
            with self.subTest(exit_code=exit_code):
                _, process, _, _, companion = self.patches()
                process.poll.return_value = exit_code
                def finish(*args, **kwargs):
                    return {"reason": kwargs["should_stop"](), "authenticated": True,
                            "steam_account_verified": True, "failure_stage": "NONE",
                            "gateway_cleanup_complete": True, "companion_group_cleanup_complete": True}
                companion.side_effect = finish
                with patch.object(launcher, "_target", return_value=None), contextlib.redirect_stdout(io.StringIO()):
                    result = self.start()
                self.assertEqual(result["game_exit_code"], exit_code)
                self.assertEqual(result["companion"]["reason"], reason)
                self.assertEqual(result["game_left_running"], exit_code is None)
                with patch.object(launcher.sys.stdin, "isatty", return_value=True), \
                     patch.object(launcher, "start", return_value=result), \
                     contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                    self.assertEqual(launcher.main(["start"]), 0 if exit_code == 0 else 1)
                process.kill.assert_not_called()
                process.terminate.assert_not_called()

    def test_cli_rejects_game_crash_observed_after_normal_companion_stop(self):
        result = {"game_exit_code": -11, "companion": {
            "reason": "COMPANION_EXITED", "authenticated": True, "steam_account_verified": True,
            "failure_stage": "NONE", "gateway_cleanup_complete": True,
            "companion_group_cleanup_complete": True}}
        error = io.StringIO()
        with patch.object(launcher.sys.stdin, "isatty", return_value=True), \
             patch.object(launcher, "start", return_value=result), \
             contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(error):
            self.assertEqual(launcher.main(["start"]), 1)
        self.assertIn("Slay the Spire 2 crashed.", error.getvalue())

    def test_live_game_crash_wins_over_group_disappearance_with_native_inventory(self):
        _, process, _, _, companion = self.patches()
        expected = self.root / "game" / launcher.game_debug.APP / launcher.game_launch.EXECUTABLE
        rows = [(process.pid, os.getuid(), str(expected), False)]
        inventory = Mock(return_value=rows)
        with patch.object(launcher.live_inventory, "prepare", return_value=contextlib.nullcontext(inventory)), \
             patch.object(launcher, "_inventory") as legacy, \
             patch.object(launcher.os, "getpgid", side_effect=ProcessLookupError), \
             contextlib.redirect_stdout(io.StringIO()):
            self.start()
            stop = companion.call_args.kwargs["should_stop"]
            self.assertEqual(stop(), "TARGET_CONFLICT")
            process.poll.return_value = -11
            self.assertEqual(stop(), "GAME_CRASHED")
            self.assertEqual(inventory.call_count, 2)
            legacy.assert_not_called()
        trace = companion.call_args.kwargs["diagnostics"]
        self.assertEqual(trace.snapshot()["failure"]["check"], "GAME_PROCESS_GROUP")
        process.kill.assert_not_called()
        process.terminate.assert_not_called()

    def test_live_game_crash_wins_when_inventory_returns_another_pid(self):
        _, process, _, _, companion = self.patches()
        with patch.object(launcher, "_target", return_value=1357), contextlib.redirect_stdout(io.StringIO()):
            self.start()
            stop = companion.call_args.kwargs["should_stop"]
            self.assertEqual(stop(), "TARGET_CONFLICT")
            process.poll.return_value = -11
            self.assertEqual(stop(), "GAME_CRASHED")

    def test_summary_reports_game_crash_confirmed_during_companion_cleanup(self):
        _, process, _, _, companion = self.patches()

        def finish(*args, **kwargs):
            reason = kwargs["should_stop"]()
            self.assertEqual(reason, "TARGET_CONFLICT")
            process.poll.return_value = -11
            return {"reason": reason, "failure_stage": "NONE", "gateway_cleanup_complete": True}

        companion.side_effect = finish
        with patch.object(launcher, "_target", return_value=None), contextlib.redirect_stdout(io.StringIO()):
            result = self.start()
        self.assertEqual(result["game_exit_code"], -11)
        self.assertFalse(result["game_left_running"])
        self.assertEqual(result["companion"], {"reason": "GAME_CRASHED",
                         "failure_stage": "GAME_PROCESS_EXIT", "gateway_cleanup_complete": True})
        summary, = (self.root / "runs").glob("main-*/summary.json")
        self.assertEqual(json.loads(summary.read_text()), result)
        process.kill.assert_not_called()
        process.terminate.assert_not_called()


    def test_inventory_and_group_failures_keep_exact_check_and_guard_outcome(self):
        import errno
        for check in ('GAME_PROCESS_INVENTORY', 'GAME_PROCESS_GROUP'):
            with self.subTest(check=check):
                trace = SupervisionDiagnostics()
                expected = self.root / 'copied-game'
                rows = [(5, os.getuid(), str(expected), False)]
                error = (subprocess.TimeoutExpired('private-token', 2) if check == 'GAME_PROCESS_INVENTORY'
                         else PermissionError(errno.EACCES, 'private-token', '/private-token'))
                with patch.object(launcher, '_inventory', side_effect=error if check == 'GAME_PROCESS_INVENTORY' else None,
                                  return_value=rows), \
                     patch.object(launcher.os, 'getpgid', side_effect=error if check == 'GAME_PROCESS_GROUP' else None,
                                  return_value=5), self.assertRaises(type(error)) as caught:
                    launcher._target(expected, 5, diagnostics=trace)
                self.assertIs(caught.exception, error)
                self.assertEqual(trace.snapshot()['failure']['check'], check)
                self.assertNotIn('private-token', json.dumps(trace.snapshot()))

    def test_live_guard_preserves_timeout_evidence_and_does_not_signal_game(self):
        _, process, _, _, companion = self.patches()
        with contextlib.redirect_stdout(io.StringIO()):
            self.start()
        error = subprocess.TimeoutExpired('private-token', 2, output=b'private-token')
        with patch.object(launcher, '_inventory', side_effect=error), self.assertRaises(subprocess.TimeoutExpired):
            companion.call_args.kwargs['should_stop']()
        trace = companion.call_args.kwargs['diagnostics']
        self.assertEqual(trace.snapshot()['failure'],
            {'check': 'GAME_PROCESS_INVENTORY', 'category': 'TIMEOUT'})
        process.kill.assert_not_called()
        process.terminate.assert_not_called()

if __name__ == "__main__":
    unittest.main()
