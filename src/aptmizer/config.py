
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import tempfile

from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit


APT_SOURCE_DIR = Path("/etc/apt/sources.list.d")
BACKUP_DIR = Path("/var/backups/aptmizer")

# Only this official Debian archive is managed in version one.
DEBIAN_ARCHIVE = "deb.debian.org"
DEBIAN_ARCHIVE_PATH = "/debian"


def require_root() -> None:
    """Ensure system configuration changes run as root."""
    if os.geteuid() != 0:
        raise PermissionError(
            "This operation requires root privileges. "
            "Run it with sudo."
        )


def normalize_url(url: str) -> str:
    """Normalize a mirror URL to exactly one trailing slash."""
    return url.strip().rstrip("/") + "/"


def sha256_file(path: Path) -> str:
    """Calculate a file's SHA-256 digest."""
    digest = hashlib.sha256()

    with path.open("rb") as file:
        for chunk in iter(lambda: file.read(65536), b""):
            digest.update(chunk)

    return digest.hexdigest()


def discover_sources(
    source_dir: Path = APT_SOURCE_DIR,
) -> list[Path]:
    """Find Deb822 source files."""
    if not source_dir.is_dir():
        return []

    return sorted(source_dir.glob("*.sources"))


def is_debian_archive(uri: str) -> bool:
    """Check whether a URI points to Debian's main archive."""
    try:
        parsed = urlsplit(uri.strip())

        return (
            parsed.scheme in {"http", "https"}
            and parsed.hostname == DEBIAN_ARCHIVE
            and parsed.path.rstrip("/") == DEBIAN_ARCHIVE_PATH
            and parsed.username is None
            and parsed.password is None
        )
    except ValueError:
        return False


def parse_stanzas(content: str) -> list[str]:
    """Split Deb822 content into stanzas while preserving formatting."""
    stanzas: list[str] = []
    current: list[str] = []

    for line in content.splitlines(keepends=True):
        if not line.strip() and current:
            current.append(line)
            stanzas.append("".join(current))
            current = []
        else:
            current.append(line)

    if current:
        stanzas.append("".join(current))

    return stanzas


def replace_archive_uri(
    content: str,
    mirror_url: str,
) -> tuple[str, int]:
    """
    Replace official Debian main archive URIs.

    Other repositories, including security repositories, remain unchanged.
    """
    mirror_url = normalize_url(mirror_url)
    stanzas = parse_stanzas(content)

    updated_stanzas: list[str] = []
    replacements = 0

    for stanza in stanzas:
        lines = stanza.splitlines(keepends=True)
        uri_line_index: int | None = None
        uri_values: list[str] = []
        uri_is_folded = False

        for index, line in enumerate(lines):
            field = re.match(
                r"^([A-Za-z][A-Za-z0-9-]*):[ \t]*(.*?)(?:\r?\n)?$",
                line,
            )

            if field:
                if field.group(1).lower() == "uris":
                    uri_line_index = index
                    uri_values.extend(field.group(2).split())
            elif (
                uri_line_index is not None
                and line.strip()
                and line[0] in (" ", "\t")
            ):
                uri_is_folded = True
                uri_values.extend(line.split())

        matching_uris = [
            uri for uri in uri_values
            if is_debian_archive(uri)
        ]

        if not matching_uris:
            updated_stanzas.append(stanza)
            continue

        if uri_is_folded:
            raise ValueError(
                "A Debian archive URIs field uses folded lines. "
                "Refusing to modify it automatically."
            )

        if uri_line_index is None:
            updated_stanzas.append(stanza)
            continue

        original_line = lines[uri_line_index]

        field = re.match(
            r"^([A-Za-z][A-Za-z0-9-]*:[ \t]*)(.*?)(\r?\n)?$",
            original_line,
        )

        if field is None:
            raise ValueError("Could not safely parse URIs field.")

        prefix, value, newline = field.groups()

        new_values = [
            mirror_url.rstrip("/") if is_debian_archive(uri) else uri
            for uri in value.split()
        ]

        lines[uri_line_index] = (
            prefix
            + " ".join(new_values)
            + (newline or "")
        )

        replacements += len(matching_uris)
        updated_stanzas.append("".join(lines))

    return "".join(updated_stanzas), replacements


def atomic_write(path: Path, content: bytes) -> None:
    """Write a file atomically while preserving its permissions and owner."""
    stat = path.stat()
    temp_path: Path | None = None

    try:
        with tempfile.NamedTemporaryFile(
            mode="wb",
            dir=path.parent,
            delete=False,
        ) as file:
            temp_path = Path(file.name)
            file.write(content)
            file.flush()
            os.fsync(file.fileno())

        os.chmod(temp_path, stat.st_mode & 0o7777)
        os.chown(temp_path, stat.st_uid, stat.st_gid)
        os.replace(temp_path, path)

    finally:
        if temp_path is not None:
            temp_path.unlink(missing_ok=True)


def create_backup(
    files: list[Path],
    backup_root: Path = BACKUP_DIR,
) -> Path:
    """Back up source files and record their original checksums."""
    timestamp = datetime.now(timezone.utc).strftime(
        "%Y%m%dT%H%M%S%fZ"
    )

    backup_path = backup_root / timestamp
    backup_path.mkdir(parents=True, exist_ok=False)

    manifest: dict[str, Any] = {
        "created_at": datetime.now(timezone.utc).isoformat(),
        "files": [],
    }

    try:
        for source in files:
            relative = source.relative_to(Path("/etc/apt"))
            destination = backup_path / relative

            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source, destination)

            manifest["files"].append({
                "path": str(relative),
                "backup": str(relative),
                "original_sha256": sha256_file(source),
            })

        manifest_path = backup_path / "manifest.json"
        manifest_path.write_text(
            json.dumps(manifest, indent=2),
            encoding="utf-8",
        )

        return backup_path

    except Exception:
        shutil.rmtree(backup_path, ignore_errors=True)
        raise


def apply_mirror(
    mirror_url: str,
    source_dir: Path = APT_SOURCE_DIR,
) -> dict[str, Any]:
    """Apply a mirror to supported Debian archive repositories."""
    require_root()

    mirror_url = normalize_url(mirror_url)

    parsed = urlsplit(mirror_url)

    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        raise ValueError("Invalid mirror URL.")

    if parsed.query or parsed.fragment or parsed.username:
        raise ValueError("Mirror URL contains unsupported components.")

    changes: dict[Path, bytes] = {}

    for source in discover_sources(source_dir):
        original = source.read_bytes()
        content = original.decode("utf-8")

        updated, count = replace_archive_uri(content, mirror_url)

        if count:
            changes[source] = updated.encode("utf-8")

    if not changes:
        raise RuntimeError(
            "No supported Debian archive repositories were found."
        )

    # Backup all affected files before modifying any of them.
    backup_path = create_backup(list(changes))

    applied: list[Path] = []

    try:
        for source, content in changes.items():
            atomic_write(source, content)
            applied.append(source)

    except Exception:
        # Roll back files already modified during this operation.
        for source in applied:
            relative = source.relative_to(Path("/etc/apt"))
            original = backup_path / relative
            atomic_write(source, original.read_bytes())

        raise

    manifest_path = backup_path / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))

    for entry in manifest["files"]:
        source = Path("/etc/apt") / entry["path"]
        entry["applied_sha256"] = sha256_file(source)

    manifest_path.write_text(
        json.dumps(manifest, indent=2),
        encoding="utf-8",
    )

    return {
        "mirror": mirror_url,
        "changed_files": [str(path) for path in changes],
        "backup": str(backup_path),
    }


def restore_backup(
    backup_root: Path = BACKUP_DIR,
) -> dict[str, Any]:
    """Restore the latest backup without overwriting external changes."""
    require_root()

    backups = sorted(
        path for path in backup_root.iterdir()
        if path.is_dir() and (path / "manifest.json").is_file()
    ) if backup_root.exists() else []

    if not backups:
        raise FileNotFoundError("No APTmizer backup was found.")

    backup_path = backups[-1]
    manifest = json.loads(
        (backup_path / "manifest.json").read_text(encoding="utf-8")
    )

    restore_items = []

    for entry in manifest["files"]:
        target = Path("/etc/apt") / entry["path"]
        original = backup_path / entry["backup"]

        if not target.is_file() or not original.is_file():
            raise RuntimeError(
                f"Cannot safely restore missing file: {target}"
            )

        if sha256_file(target) != entry.get("applied_sha256"):
            raise RuntimeError(
                f"{target} changed after APTmizer applied its mirror. "
                "Refusing to overwrite external changes."
            )

        restore_items.append((target, original))

    for target, original in restore_items:
        atomic_write(target, original.read_bytes())

    return {
        "restored_files": [str(target) for target, _ in restore_items],
        "backup": str(backup_path),
    }


def get_active_mirror(
    source_dir: Path = APT_SOURCE_DIR,
) -> list[dict[str, str]]:
    """Return currently configured official Debian archive URIs."""
    active: list[dict[str, str]] = []

    for source in discover_sources(source_dir):
        content = source.read_text(encoding="utf-8")

        for stanza in parse_stanzas(content):
            fields = re.findall(
                r"(?im)^URIs:[ \t]*(.*)$",
                stanza,
            )

            for field in fields:
                for uri in field.split():
                    if is_debian_archive(uri):
                        active.append({
                            "file": str(source),
                            "uri": uri,
                        })

    return active