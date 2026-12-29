#!/usr/bin/env python3
"""Update Radio-Active from the newest published GitHub release.

This module uses only the Python standard library. run.sh calls it before the
web app starts. If GitHub cannot be reached, the installed version still starts.
"""

from __future__ import annotations

import io
import json
import os
import pathlib
import re
import shutil
import tempfile
import time
import urllib.error
import urllib.request
import zipfile

ROOT = pathlib.Path(__file__).resolve().parent
REPO = "N4ZXI/radio-active"
RELEASES_URL = f"https://api.github.com/repos/{REPO}/releases?per_page=30"
USER_AGENT = "Radio-Active-Updater"
CACHE_DIR = ROOT / "cache" / "updates"
BACKUP_DIR = CACHE_DIR / "backups"
SKIP_PARTS = {
    ".git", ".venv", "backups", "cache", ".freebuff", ".cloud-attachments", "__pycache__", "dist",
}
REQUIRED = ("app.py", "run.sh", "requirements.txt", "static/index.html")
EXECUTABLES = (
    "run.sh", "updater.py", "tools/radio-active-desktop.sh", "tools/install_desktop_shortcut.sh",
)
VERSION_RE = re.compile(r'^APP_VERSION\s*=\s*"([^"]+)"', re.MULTILINE)
TAG_RE = re.compile(r"^v?(\d+\.\d+\.\d+)$")
MAX_ARCHIVE_BYTES = 20 * 1024 * 1024
MAX_EXTRACTED_BYTES = 40 * 1024 * 1024
BACKUP_KEEP = 3


class UpdateError(Exception):
    pass


def log(message: str) -> None:
    print(f"[update] {message}", flush=True)


def version_key(value: str) -> tuple[int, int, int]:
    match = re.fullmatch(r"(\d+)\.(\d+)\.(\d+)", value or "")
    if not match:
        raise UpdateError(f"version {value!r} is not in 0.feature.patch format")
    return int(match.group(1)), int(match.group(2)), int(match.group(3))


def read_version(path: pathlib.Path) -> str:
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise UpdateError(f"cannot read {path.name}: {exc}") from exc
    match = VERSION_RE.search(text)
    if not match:
        raise UpdateError(f"cannot find APP_VERSION in {path.name}")
    value = match.group(1)
    version_key(value)
    return value


def local_version() -> str:
    return read_version(ROOT / "app.py")


def fetch(url: str, timeout: float) -> bytes:
    request = urllib.request.Request(
        url,
        headers={
            "User-Agent": USER_AGENT,
            "Accept": "application/vnd.github+json, application/octet-stream",
        },
    )
    with urllib.request.urlopen(request, timeout=timeout) as response:
        chunks: list[bytes] = []
        total = 0
        while True:
            chunk = response.read(64 * 1024)
            if not chunk:
                break
            total += len(chunk)
            if total > MAX_ARCHIVE_BYTES:
                raise UpdateError("download is larger than the update limit")
            chunks.append(chunk)
        return b"".join(chunks)


def latest_release() -> dict | None:
    releases = json.loads(fetch(RELEASES_URL, timeout=5).decode("utf-8"))
    if not isinstance(releases, list):
        raise UpdateError("GitHub returned an unexpected release list")
    best = None
    for release in releases:
        if not isinstance(release, dict) or release.get("draft"):
            continue
        tag = str(release.get("tag_name") or "")
        match = TAG_RE.fullmatch(tag)
        if not match:
            continue
        version = match.group(1)
        if best is None or version_key(version) > version_key(best["version"]):
            best = {
                "tag": tag,
                "version": version,
                "zipball_url": release.get("zipball_url")
                or f"https://github.com/{REPO}/archive/refs/tags/{tag}.zip",
                "html_url": release.get("html_url") or "",
            }
    return best


def extract_archive(data: bytes, dest: pathlib.Path) -> pathlib.Path:
    try:
        archive = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile as exc:
        raise UpdateError("download is not a valid zip archive") from exc
    with archive:
        members = archive.infolist()
        if sum(info.file_size for info in members) > MAX_EXTRACTED_BYTES:
            raise UpdateError("update archive is larger than the extracted-size limit")
        dest_root = dest.resolve()
        for info in members:
            if info.is_dir():
                continue
            relative = pathlib.PurePosixPath(info.filename)
            if relative.is_absolute() or ".." in relative.parts:
                raise UpdateError("update archive contains an unsafe path")
            if (info.external_attr >> 16) & 0o170000 == 0o120000:
                raise UpdateError("update archive contains a symbolic link")
            target = (dest / pathlib.Path(*relative.parts)).resolve()
            if not target.is_relative_to(dest_root):
                raise UpdateError("update archive contains an unsafe path")
            target.parent.mkdir(parents=True, exist_ok=True)
            with archive.open(info) as source, target.open("wb") as output:
                shutil.copyfileobj(source, output)
            mode = (info.external_attr >> 16) & 0o777
            if mode:
                target.chmod(mode)
    roots = [path for path in [dest, *dest.iterdir()] if path.is_dir() and (path / "app.py").is_file()]
    if len(roots) != 1:
        raise UpdateError("update archive does not contain one project folder")
    return roots[0]


def validate_project(project: pathlib.Path, expected_version: str) -> None:
    for relative in REQUIRED:
        if not (project / relative).is_file():
            raise UpdateError(f"update is missing {relative}")
    remote_version = read_version(project / "app.py")
    if remote_version != expected_version:
        raise UpdateError(
            f"update version {remote_version} does not match release version {expected_version}"
        )
    for path in project.rglob("*.py"):
        relative = path.relative_to(project)
        if any(part in SKIP_PARTS for part in relative.parts):
            continue
        try:
            compile(path.read_text(encoding="utf-8"), str(relative), "exec")
        except (SyntaxError, UnicodeDecodeError) as exc:
            raise UpdateError(f"update has an invalid Python file ({relative}): {exc}") from exc


def collect_files(project: pathlib.Path) -> list[pathlib.Path]:
    files: list[pathlib.Path] = []
    for path in sorted(project.rglob("*")):
        relative = path.relative_to(project)
        if any(part in SKIP_PARTS for part in relative.parts):
            continue
        if path.is_symlink() or not path.is_file():
            continue
        files.append(relative)
    if pathlib.Path("app.py") not in files:
        raise UpdateError("update has no project files")
    return files


def set_executables(base: pathlib.Path) -> None:
    for relative in EXECUTABLES:
        path = base / relative
        if path.is_file():
            path.chmod(path.stat().st_mode | 0o111)


def backup_current(files: list[pathlib.Path], old_version: str) -> pathlib.Path:
    BACKUP_DIR.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    backup = BACKUP_DIR / f"{old_version}-{stamp}.zip"
    with zipfile.ZipFile(backup, "w", zipfile.ZIP_DEFLATED) as archive:
        for relative in files:
            path = ROOT / relative
            if path.is_file() and not path.is_symlink():
                archive.write(path, relative.as_posix())
    backups = sorted(BACKUP_DIR.glob("*.zip"), key=lambda p: p.stat().st_mtime, reverse=True)
    for old in backups[BACKUP_KEEP:]:
        old.unlink(missing_ok=True)
    return backup


def restore_backup(backup: pathlib.Path) -> None:
    with zipfile.ZipFile(backup) as archive:
        for info in archive.infolist():
            if info.is_dir():
                continue
            relative = pathlib.PurePosixPath(info.filename)
            if relative.is_absolute() or ".." in relative.parts:
                continue
            target = ROOT / pathlib.Path(*relative.parts)
            target.parent.mkdir(parents=True, exist_ok=True)
            with archive.open(info) as source, target.open("wb") as output:
                shutil.copyfileobj(source, output)


def apply_update(project: pathlib.Path, files: list[pathlib.Path], old_version: str) -> pathlib.Path:
    backup = backup_current(files, old_version)
    try:
        for relative in files:
            source = project / relative
            target = ROOT / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            temporary = target.with_name(f".{target.name}.update-{os.getpid()}")
            shutil.copy2(source, temporary)
            os.replace(temporary, target)
        set_executables(ROOT)
    except Exception as exc:  # noqa: BLE001 - try to roll back every apply failure
        try:
            restore_backup(backup)
            set_executables(ROOT)
            note = f"previous files restored from {backup.relative_to(ROOT)}"
        except Exception as restore_exc:  # noqa: BLE001 - report both failures
            note = f"rollback failed: {restore_exc}; backup is at {backup}"
        raise UpdateError(f"could not apply update ({exc}); {note}") from exc
    return backup


def update() -> int:
    try:
        current = local_version()
    except UpdateError as exc:
        log(f"cannot read installed version ({exc}); skipping update check.")
        return 0

    try:
        release = latest_release()
    except Exception as exc:  # noqa: BLE001 - startup must continue offline
        log(f"update check skipped: {exc}. Starting Radio-Active {current}.")
        return 0

    if release is None:
        log(f"no published releases found. Starting Radio-Active {current}.")
        return 0
    if version_key(release["version"]) <= version_key(current):
        log(f"Radio-Active {current} is up to date (latest release {release['tag']}).")
        return 0

    log(f"release {release['tag']} found (installed {current}). Updating...")
    try:
        data = fetch(release["zipball_url"], timeout=25)
        CACHE_DIR.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix="stage-", dir=CACHE_DIR) as temporary:
            project = extract_archive(data, pathlib.Path(temporary))
            validate_project(project, release["version"])
            files = collect_files(project)
            backup = apply_update(project, files, current)
        log(
            f"updated to Radio-Active {release['version']}. "
            f"Previous files saved at {backup.relative_to(ROOT)}."
        )
    except Exception as exc:  # noqa: BLE001 - keep the installed version usable
        log(f"update failed: {exc}. Starting Radio-Active {current}.")
    return 0


if __name__ == "__main__":
    raise SystemExit(update())
