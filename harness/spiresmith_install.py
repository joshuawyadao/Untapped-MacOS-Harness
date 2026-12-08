"""Publish and select the verified artwork-enabled Spiresmith Companion."""

import argparse
import json
import mmap
import os
from pathlib import Path
import re
import shutil
import stat
import sys
import tempfile

from . import main_account, spiresmith_trial, ui_update
from .asar import Archive, HarnessError, PREVIEW_ROOT, sha256

DIRECTORY = "companion-spiresmith-v1"
_APP = "Companion.app"
_METADATA = ("manifest.json", "signing.json")
_PAYLOAD = {_APP, *_METADATA}
_MAX_METADATA = 2 * 1024 * 1024
_SHA256 = re.compile(r"[0-9a-f]{64}\Z")


def _private(path):
    from .main_companion import _private_directory
    return _private_directory(path)


def _metadata(session, name):
    parent = main_account._open_directory(session, os.getuid())
    try:
        fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=parent)
        with os.fdopen(fd, "rb") as stream:
            info = os.fstat(stream.fileno())
            if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_uid != os.getuid()
                    or stat.S_IMODE(info.st_mode) != 0o600 or info.st_size > _MAX_METADATA):
                raise HarnessError("Spiresmith Companion metadata is unsafe")
            raw = stream.read(_MAX_METADATA + 1)
            if len(raw) > _MAX_METADATA:
                raise HarnessError("Spiresmith Companion metadata is too large")
            return raw
    finally:
        os.close(parent)


def _verify_bundle_paths(app):
    info = app.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid():
        raise HarnessError("Spiresmith Companion bundle is unsafe")
    for path in app.rglob("*"):
        info = path.lstat()
        if stat.S_ISLNK(info.st_mode):
            if os.path.isabs(os.readlink(path)) or not path.resolve(strict=True).is_relative_to(app):
                raise HarnessError("Spiresmith Companion bundle link escapes its bundle")
        elif not (stat.S_ISDIR(info.st_mode) or (stat.S_ISREG(info.st_mode) and info.st_nlink == 1)):
            raise HarnessError("Spiresmith Companion bundle contains an unsupported entry")


def _verify_artwork(app, manifest):
    count = manifest.get("spiresmith_preview_assets") if isinstance(manifest, dict) else None
    if type(count) is not int or count <= 0:
        raise HarnessError("Spiresmith Companion requires embedded card artwork")

    # The signed hash has already been checked. Inspect its packed asset table
    # without reading the full archive into a second Python bytes object.
    archive_path = app / "Contents/Resources/app.asar"
    parent = main_account._open_directory(archive_path.parent)
    try:
        fd = os.open(archive_path.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=parent)
        with os.fdopen(fd, "rb") as stream:
            info = os.fstat(stream.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                raise HarnessError("Spiresmith Companion archive is unsafe")
            with mmap.mmap(stream.fileno(), 0, access=mmap.ACCESS_READ) as view:
                archive = Archive(view)
                assets = [entry for path, entry in archive.files.items()
                          if path.startswith(PREVIEW_ROOT + "/")]
    finally:
        os.close(parent)
    if len(assets) != count or any("offset" not in entry or entry.get("unpacked") or "link" in entry
                                   or entry["size"] <= 0 for entry in assets):
        raise HarnessError("Spiresmith Companion embedded artwork differs from its manifest")


def _verified(session, *, manifest_sha256=None, exact_payload=False):
    session = _private(session)
    try:
        if exact_payload and {entry.name for entry in session.iterdir()} != _PAYLOAD:
            raise HarnessError("Unexpected files in the installed Spiresmith Companion")
        metadata = {name: _metadata(session, name) for name in _METADATA}
        digest = sha256(metadata["manifest.json"])
        if manifest_sha256 is not None and digest != manifest_sha256:
            raise HarnessError("Spiresmith Companion manifest differs from the launcher pin")
        manifest = json.loads(metadata["manifest.json"])
        app = session / _APP
        _verify_bundle_paths(app)
        spiresmith_trial.verify_candidate(session)
        _verify_artwork(app, manifest)
        if any(_metadata(session, name) != raw for name, raw in metadata.items()):
            raise HarnessError("Spiresmith Companion metadata changed during verification")
    except HarnessError:
        raise
    except (OSError, ValueError, KeyError, RuntimeError) as exc:
        raise HarnessError("Spiresmith Companion verification failed") from exc
    return digest, metadata


def manifest_digest(source: Path) -> str:
    """Validate the signed source and return the raw manifest's SHA-256."""
    digest, _ = _verified(source)
    return digest


def select(root: Path, manifest_sha256: str) -> Path:
    """Select only the exact installed Companion pinned when building the launcher."""
    if not isinstance(manifest_sha256, str) or not _SHA256.fullmatch(manifest_sha256):
        raise HarnessError("Invalid Spiresmith Companion manifest pin")
    destination = _private(root) / DIRECTORY
    _verified(destination, manifest_sha256=manifest_sha256, exact_payload=True)
    return destination


def install(root: Path, source: Path) -> str:
    """Publish a verified signed copy under the caller's desktop session lock."""
    root, source = _private(root), _private(source)
    source_app = source / _APP
    if root.is_relative_to(source_app):
        raise HarnessError("Spiresmith installation root must be outside the source bundle")
    destination = root / DIRECTORY
    manifest_sha256, metadata = _verified(source)
    source_tree = ui_update._tree(source_app)
    if destination.exists() or destination.is_symlink():
        _, current = _verified(destination, manifest_sha256=manifest_sha256, exact_payload=True)
        if current != metadata or ui_update._tree(destination / _APP) != source_tree:
            raise HarnessError("A different Spiresmith Companion is already retained")
        return manifest_sha256

    with tempfile.TemporaryDirectory(prefix="spiresmith-install-", dir=root) as directory:
        stage = Path(directory) / "payload"
        stage.mkdir(mode=0o700)
        shutil.copytree(source_app, stage / _APP, symlinks=True)
        for name, raw in metadata.items():
            fd = os.open(stage / name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
            with os.fdopen(fd, "wb") as stream:
                stream.write(raw)
        _, copied = _verified(stage, manifest_sha256=manifest_sha256, exact_payload=True)
        if copied != metadata or ui_update._tree(stage / _APP) != source_tree:
            raise HarnessError("Spiresmith Companion changed during staging")
        if destination.exists() or destination.is_symlink():
            raise HarnessError("Spiresmith Companion publication destination already exists")
        stage.rename(destination)
    return manifest_sha256


def main(argv=None):
    from . import desktop_launcher, main_launcher

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--session", required=True, type=Path, help="Verified artwork-enabled signed session")
    args = parser.parse_args(argv)
    try:
        root, _, _ = main_launcher._prepared()
        with desktop_launcher.session_lock(root):
            install(root, args.session.absolute())
    except (HarnessError, OSError):
        print("Could not stage Spiresmith. Check the signed session and close any active launcher session.",
              file=sys.stderr)
        return 1
    print("The verified Spiresmith Companion is staged for the desktop launcher.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
