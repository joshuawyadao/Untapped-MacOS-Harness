"""Private Spiresmith publication and pinning using only synthetic bundles."""

from contextlib import redirect_stderr, redirect_stdout
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from harness import spiresmith_install as installer
from harness import desktop_launcher
from harness.asar import HarnessError, PREVIEW_ROOT, sha256
from tests.test_harness import synthetic_archive


class SpiresmithInstallTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        scratch = Path(temporary.name).resolve()
        self.root = scratch / "workspace"
        self.root.mkdir(mode=0o700)
        self.source = scratch / "signed"
        self.source.mkdir(mode=0o700)
        self.app = self.source / "Companion.app"
        self.archive_path = self.app / "Contents/Resources/app.asar"
        self.archive_path.parent.mkdir(parents=True)
        self.archive_path.write_bytes(synthetic_archive({
            f"{PREVIEW_ROOT}/layers/frame_attack_necrobinder.png": b"inert png fixture",
            f"{PREVIEW_ROOT}/portraits/necrobinder/banshees_cry.webp": b"inert webp fixture",
            "app.js": b"inert app fixture",
        }))
        self.resource = self.app / "Contents/Resources/fixture.txt"
        self.resource.write_bytes(b"signed dummy resource")
        self.link = self.app / "Contents/ResourceAlias"
        self.link.symlink_to("Resources", target_is_directory=True)
        self.manifest = {"spiresmith_preview_assets": 2, "companion_version": "3.13.1",
                         "patched_asar_sha256": sha256(self.archive_path.read_bytes())}
        self._private_json(self.source / "manifest.json", self.manifest)
        self._private_json(self.source / "signing.json", {"schema": 1})
        self.destination = self.root / installer.DIRECTORY
        mock = patch.object(installer.spiresmith_trial, "verify_candidate", side_effect=lambda path: path)
        self.verify = mock.start()
        self.addCleanup(mock.stop)

    @staticmethod
    def _private_json(path, value):
        path.write_text(json.dumps(value, indent=2) + "\n")
        path.chmod(0o600)

    def test_publish_exact_files_and_select_pinned_signed_copy(self):
        (self.source / "profile").mkdir(mode=0o700)
        (self.source / "profile" / "credentials-fixture").write_text("never copy")
        (self.source / "example.log").write_text("never copy")
        digest = sha256((self.source / "manifest.json").read_bytes())
        self.assertEqual(installer.manifest_digest(self.source), digest)
        self.assertEqual(installer.install(self.root, self.source), digest)
        self.assertEqual(installer.select(self.root, digest), self.destination)
        self.assertEqual({entry.name for entry in self.destination.iterdir()},
                         {"Companion.app", "manifest.json", "signing.json"})
        self.assertEqual((self.destination / "Companion.app/Contents/Resources/app.asar").read_bytes(),
                         self.archive_path.read_bytes())
        self.assertEqual(os.readlink(self.destination / "Companion.app/Contents/ResourceAlias"), "Resources")
        self.assertEqual(self.destination.stat().st_mode & 0o777, 0o700)
        for name in ("manifest.json", "signing.json"):
            self.assertEqual((self.destination / name).read_bytes(), (self.source / name).read_bytes())
            self.assertEqual((self.destination / name).stat().st_mode & 0o777, 0o600)
        verified_paths = [args[0] for args, _ in self.verify.call_args_list]
        self.assertEqual(verified_paths[0:2], [self.source, self.source])
        self.assertEqual(verified_paths[2].parent.parent, self.root)
        self.assertNotEqual(verified_paths[2], self.destination)
        self.assertEqual(verified_paths[3], self.destination)

    def test_staging_command_publishes_while_holding_the_desktop_lock(self):
        install = installer.install

        def install_under_lock(root, source):
            with self.assertRaisesRegex(HarnessError, "Another launcher session is running"):
                with desktop_launcher.session_lock(root):
                    self.fail("Staging must hold the desktop lock")
            return install(root, source)

        with patch.object(desktop_launcher.main_launcher, "_prepared", return_value=(self.root, None, None)), \
                patch.object(installer, "install", side_effect=install_under_lock), redirect_stdout(io.StringIO()):
            self.assertEqual(installer.main(["--session", str(self.source)]), 0)
        self.assertEqual(installer.select(self.root, installer.manifest_digest(self.source)), self.destination)

    def test_staging_command_releases_lock_on_verification_failure(self):
        error = io.StringIO()
        with patch.object(desktop_launcher.main_launcher, "_prepared", return_value=(self.root, None, None)), \
                patch.object(installer, "install", side_effect=HarnessError("private session details")), \
                redirect_stderr(error):
            self.assertEqual(installer.main(["--session", str(self.source)]), 1)
        self.assertEqual(error.getvalue(),
                         "Could not stage Spiresmith. Check the signed session and close any active launcher session.\n")
        with desktop_launcher.session_lock(self.root):
            self.assertFalse(self.destination.exists())

    def test_identical_reinstall_reuses_retained_copy_and_rejects_different_content(self):
        digest = installer.install(self.root, self.source)
        original_inode = self.destination.stat().st_ino
        self.assertEqual(installer.install(self.root, self.source), digest)
        self.assertEqual(self.destination.stat().st_ino, original_inode)
        resource = self.destination / self.resource.relative_to(self.source)
        resource.write_bytes(b"different bytes under the same manifest")
        with self.assertRaisesRegex(HarnessError, "different Spiresmith Companion"):
            installer.install(self.root, self.source)
        self.assertEqual(resource.read_bytes(), b"different bytes under the same manifest")
        resource.write_bytes(self.resource.read_bytes())
        self._private_json(self.destination / "signing.json", {"schema": 1, "different": True})
        with self.assertRaisesRegex(HarnessError, "different Spiresmith Companion"):
            installer.install(self.root, self.source)
        self.assertEqual(self.destination.stat().st_ino, original_inode)

    def test_select_fails_closed_for_missing_pin_metadata_change_and_added_files(self):
        digest = installer.manifest_digest(self.source)
        with self.assertRaises(HarnessError):
            installer.select(self.root, digest)
        installer.install(self.root, self.source)
        with self.assertRaises(HarnessError):
            installer.select(self.root, digest.upper())
        with self.assertRaisesRegex(HarnessError, "launcher pin"):
            installer.select(self.root, "0" * 64)
        self._private_json(self.destination / "manifest.json", {**self.manifest, "extra": True})
        with self.assertRaisesRegex(HarnessError, "launcher pin"):
            installer.select(self.root, digest)
        self._private_json(self.destination / "manifest.json", self.manifest)
        (self.destination / "profile").mkdir()
        with self.assertRaisesRegex(HarnessError, "Unexpected files"):
            installer.select(self.root, digest)

    def test_artwork_count_must_be_positive_integer_and_match_packed_archive(self):
        for value in (None, 0, True, 2.0, "2", 1, 3):
            with self.subTest(count=value):
                self._private_json(self.source / "manifest.json", {**self.manifest, "spiresmith_preview_assets": value})
                with self.assertRaises(HarnessError):
                    installer.manifest_digest(self.source)
        self._private_json(self.source / "manifest.json", self.manifest)
        self.archive_path.write_bytes(synthetic_archive({"app.js": b"art-less signed-shaped input"}))
        with self.assertRaisesRegex(HarnessError, "embedded artwork differs"):
            installer.install(self.root, self.source)
        self.assertFalse(self.destination.exists())

    def test_unsafe_roots_and_payload_indirection_are_rejected(self):
        redirected = self.root.parent / "redirected"
        redirected.symlink_to(self.root, target_is_directory=True)
        with self.assertRaises(HarnessError):
            installer.install(redirected, self.source)
        self.root.chmod(0o755)
        with self.assertRaises(HarnessError):
            installer.install(self.root, self.source)
        self.root.chmod(0o700)
        self.destination.symlink_to(self.source, target_is_directory=True)
        with self.assertRaises(HarnessError):
            installer.install(self.root, self.source)
        self.assertTrue(self.destination.is_symlink())
        self.destination.unlink()
        self.verify.reset_mock()
        outside = self.source.parent / "shared"
        self.resource.rename(outside)
        self.resource.symlink_to(outside)
        with self.assertRaisesRegex(HarnessError, "bundle link escapes"):
            installer.install(self.root, self.source)
        self.assertFalse(self.destination.exists())
        self.verify.assert_not_called()

    def test_private_metadata_rejects_document_links_and_insecure_modes(self):
        metadata = self.source / "manifest.json"
        other = self.source.parent / "shared-receipt.json"
        metadata.rename(other)
        metadata.symlink_to(other)
        with self.assertRaises(HarnessError):
            installer.manifest_digest(self.source)
        metadata.unlink()
        os.link(other, metadata)
        with self.assertRaises(HarnessError):
            installer.manifest_digest(self.source)
        other.unlink()
        metadata.chmod(0o644)
        with self.assertRaises(HarnessError):
            installer.manifest_digest(self.source)
        self.verify.assert_not_called()

    def test_failure_in_staging_does_not_publish_or_change_source(self):
        original = self.resource.read_bytes()

        def reject_copy(path):
            if path != self.source:
                raise HarnessError("Synthetic signature failure")
            return path

        self.verify.side_effect = reject_copy
        with self.assertRaisesRegex(HarnessError, "Synthetic signature failure"):
            installer.install(self.root, self.source)
        self.assertEqual(list(self.root.iterdir()), [])
        self.assertEqual(self.resource.read_bytes(), original)

        def modify_copy(path):
            if path != self.source:
                (path / self.resource.relative_to(self.source)).write_bytes(b"staged but different")
            return path

        self.verify.side_effect = modify_copy
        with self.assertRaisesRegex(HarnessError, "changed during staging"):
            installer.install(self.root, self.source)
        self.assertEqual(list(self.root.iterdir()), [])
        self.assertEqual(self.resource.read_bytes(), original)


if __name__ == "__main__":
    unittest.main()
